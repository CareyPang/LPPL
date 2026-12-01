"""lppls_stock_screen_v1 的美股日线：新浪不复权日线 + 新浪前复权因子，一只股票一个 CSV（可续跑）。

名单来自 SEC company_tickers_exchange.json（NYSE、Nasdaq）。新浪接口没有公开的授权条款，只用于个人研究，数据不进仓库。
"""
from __future__ import annotations

import argparse
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import requests

HEADERS = {"Referer": "https://finance.sina.com.cn/"}
DAILY = "https://stock.finance.sina.com.cn/usstock/api/jsonp.php/var/US_MinKService.getDailyK"
FACTOR = "https://finance.sina.com.cn/us_stock/company/reinstatement/{}_qfq.js"
BARS, PAUSE = 4000, 0.4
LAST_DATE = "2025-09-30"  # 登记：2025-10 之后的数据留作复验，不落盘


def us_tickers(path: Path) -> list[str]:
    rows = json.loads(path.read_text(encoding="utf-8"))["data"]
    return sorted({r[2].replace("-", ".") for r in rows if r[3] in ("NYSE", "Nasdaq") and r[2]})


def adjust(bars: pd.DataFrame, factors: list[dict]) -> pd.Series:
    """按比例复权的收盘价：只把每次拆股、分红折进当天的涨跌幅，某日之前的价格比值不受之后的分红影响。

    新浪因子为“前复权价 = 原价 × f + c”，每条从它的日期起生效。相邻两条之间 f 的变化是拆股，c 的变化是分红。
    """
    table = pd.DataFrame(factors)[["d", "f", "c"]].astype({"f": float, "c": float}).sort_values("d")
    at = (table.d.searchsorted(bars.date, side="right") - 1).clip(min=0)
    f, c = table.f.to_numpy()[at], table.c.to_numpy()[at]
    scaled = bars.close.to_numpy() * f
    ratio = np.ones(len(bars))
    ratio[1:] = scaled[1:] / (scaled[:-1] - np.diff(c))
    return pd.Series(np.cumprod(ratio) * bars.close.iloc[0], index=bars.index)


def _get(url: str, **kwargs) -> str:
    response = requests.get(url, headers=HEADERS, timeout=30, **kwargs)
    if response.status_code == 404:
        return ""
    response.raise_for_status()
    return response.text


def fetch(ticker: str) -> pd.DataFrame | None:
    """没有这只股票返回 None；接口出错或返回看不懂的内容则抛错，不当成“没有数据”。"""
    text = _get(DAILY, params={"symbol": ticker, "num": BARS})
    found = re.search(r"\((\[.+\])\)", text)
    if not found:
        if "(null)" in text:
            return None
        raise ValueError(f"{ticker} 日线返回异常")
    raw = pd.DataFrame(json.loads(found.group(1)))
    bars = pd.DataFrame({"date": raw.d, "open": raw.o.astype(float), "close": raw.c.astype(float),
                         "volume": raw.v.astype(float), "amount": raw.get("a", pd.Series(dtype=float)).astype(float)})
    bars = bars[bars.date <= LAST_DATE].reset_index(drop=True)
    if bars.empty:
        return None
    time.sleep(PAUSE)
    text = _get(FACTOR.format(ticker))
    found = re.search(r"=\s*(\{.+\})", text, re.S)
    if text and not found:
        raise ValueError(f"{ticker} 复权因子返回异常")
    factors = (json.loads(found.group(1)).get("data") if found else None) or [{"d": "1900-01-01", "f": 1, "c": 0}]
    bars["adj"] = adjust(bars, factors)
    return bars


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tickers", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=3)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    def one(ticker: str) -> str:
        path = args.out / f"{ticker}.csv"
        if path.exists():
            return "have"
        for attempt in range(3):
            try:
                bars = fetch(ticker)
                break
            except (requests.RequestException, ValueError, KeyError):
                time.sleep(5 * (attempt + 1))
        else:
            return "error"
        time.sleep(PAUSE)
        (bars if bars is not None else pd.DataFrame(columns=["date"])).to_csv(path.with_suffix(".tmp"), index=False)
        path.with_suffix(".tmp").rename(path)
        return "ok" if bars is not None else "empty"

    tickers = us_tickers(args.tickers)
    with ThreadPoolExecutor(args.threads) as pool:
        counts = pd.Series(list(pool.map(one, tickers))).value_counts().to_dict()
    print(json.dumps({"tickers": len(tickers), **counts}))


if __name__ == "__main__":
    main()
