"""东方财富概念板块成分名单（当天的名单，不是历史名单），供盘口数字按概念统计。

口径：
- 只取概念题材。地域板块、申万行业、指数成分、资金与持仓标签、业绩与股价状态标签都不算概念，按名字剔除；
- 成分少于 MIN_MEMBERS 或多于 MAX_MEMBERS 只的不取（太少没有统计意义，太多等于全市场）；
- 只含沪深 A 股，与盘口数字的范围一致。
"""
from __future__ import annotations

import argparse
import re
import time
from datetime import date
from pathlib import Path

import pandas as pd
import requests

URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
REPORT = "RPT_F10_CORETHEME_BOARDTYPE"
MIN_MEMBERS, MAX_MEMBERS, MIN_BOARDS = 15, 1000, 200
NOT_THEME = re.compile(
    r"融资融券|股通$|基金|机构|QFII|社保|保险|信托|券商重仓|私募|昨日|破发|破增发|破净|标准普尔|富时|MSCI|亏损|回购|增持|减持|"
    r"增发|定增|预增|预减|预盈|首亏|扭亏|中报|季报|年报|小盘|中盘|大盘|微盘|低价股|百元股|超跌|历史新高|风险提示|ST|次新|"
    r"转债|AH股|B股|HS300|上证|深证|深成|中证|创业|科创板|北证|风格|权重股|行业龙头|热股|股东户数|高成长|海外业务|贬值|升值|"
    r"板块$|特区|长江三角|西部大开发|一带一路|送转|举牌|壳资源|注册制|茅指数|宁组合|红利|高股息|股权激励|股权转让|解禁|东方财富|"
    r"市净率|市盈率|股权分散|外资背景|控制权变更|养老金|多板|连板|周期股|参股新三板|独角兽|中字头|新高|趋势股|题材股|金股|超级品牌|"
    r"央视50|重仓|持股|价值股|反转股|微利股|调研|股权集中|摘帽|自贸|自由贸易港|京津冀|滨海新区|雄安|东北振兴|沪企改革"
)


def _page(number: int, retries: int) -> dict:
    params = {
        "reportName": REPORT, "columns": "SECURITY_CODE,BOARD_NAME,BOARD_TYPE",
        "pageSize": 500, "pageNumber": number, "sortColumns": "SECURITY_CODE,BOARD_CODE", "sortTypes": "1,1",
        "source": "WEB", "client": "WEB",
    }
    for attempt in range(retries):
        try:
            response = requests.get(URL, params=params, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
            result = response.json().get("result")
            if result and result.get("data"):
                return result
        except (requests.RequestException, ValueError):
            pass
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"概念成分第 {number} 页取数失败")


def select(rows: pd.DataFrame, snapshot: str) -> pd.DataFrame:
    """rows：SECURITY_CODE / BOARD_NAME / BOARD_TYPE。"""
    frame = rows.loc[rows["BOARD_TYPE"].isna() | (rows["BOARD_TYPE"] == "")]
    frame = frame.loc[frame["SECURITY_CODE"].str.match(r"^(00|30|60|68)\d{4}$")]
    frame = frame.loc[~frame["BOARD_NAME"].str.contains(NOT_THEME)]
    frame = frame.drop_duplicates(["BOARD_NAME", "SECURITY_CODE"])
    size = frame.groupby("BOARD_NAME")["SECURITY_CODE"].transform("size")
    frame = frame.loc[(size >= MIN_MEMBERS) & (size <= MAX_MEMBERS)]
    out = pd.DataFrame({
        "concept": frame["BOARD_NAME"].str.strip(), "code": frame["SECURITY_CODE"], "snapshot": snapshot,
    })
    return out.sort_values(["concept", "code"]).reset_index(drop=True)


def fetch(snapshot: str, retries: int = 4, pause: float = 0.4) -> pd.DataFrame:
    first = _page(1, retries)
    rows = list(first["data"])
    for number in range(2, int(first["pages"]) + 1):
        time.sleep(pause)
        rows.extend(_page(number, retries)["data"])
    members = select(pd.DataFrame(rows), snapshot)
    if members["concept"].nunique() < MIN_BOARDS:
        raise RuntimeError(f"概念板块只有 {members['concept'].nunique()} 个，少于 {MIN_BOARDS}，不覆盖原名单")
    return members


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--snapshot", default=date.today().isoformat())
    args = parser.parse_args(argv)
    members = fetch(args.snapshot)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    members.to_csv(args.out, index=False)
    print(f"{args.out}: {members['concept'].nunique()} 个概念，{members['code'].nunique()} 只股票，{len(members)} 行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
