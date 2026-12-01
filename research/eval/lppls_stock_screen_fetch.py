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

import pandas as pd
import requests

HEADERS = {"Referer": "https://finance.sina.com.cn/"}
DAILY = "https://stock.finance.sina.com.cn/usstock/api/jsonp.php/var/US_MinKService.getDailyK"
FACTOR = "https://finance.sina.com.cn/us_stock/company/reinstatement/{}_qfq.js"
BARS, PAUSE = 4000, 0.4


def us_tickers(path: Path) -> list[str]:
    rows = json.loads(path.read_text(encoding="utf-8"))["data"]
    return sorted({r[2].replace("-", ".") for r in rows if r[3] in ("NYSE", "Nasdaq") and r[2]})


def adjust(bars: pd.DataFrame, factors: list[dict]) -> pd.Series:
    """前复权价 = 原价 × f + c；每条因子从它的日期起生效，到下一条更晚的因子为止。"""
    table = pd.DataFrame(factors)[["d", "f", "c"]].astype({"f": float, "c": float}).sort_values("d")
    at = table.d.searchsorted(bars.date, side="right") - 1
    at = at.clip(min=0)
    return bars.close * table.f.to_numpy()[at] + table.c.to_numpy()[at]


def fetch(ticker: str) -> pd.DataFrame | None:
    text = requests.get(DAILY, params={"symbol": ticker, "num": BARS}, headers=HEADERS, timeout=30).text
    found = re.search(r"\((\[.+\])\)", text)
    if not found:
        return None
    raw = pd.DataFrame(json.loads(found.group(1)))
    bars = pd.DataFrame({"date": raw.d, "open": raw.o.astype(float), "close": raw.c.astype(float),
                         "volume": raw.v.astype(float), "amount": raw.get("a", pd.Series(dtype=float)).astype(float)})
    time.sleep(PAUSE)
    text = requests.get(FACTOR.format(ticker), headers=HEADERS, timeout=30).text
    found = re.search(r"=\s*(\{.+\})", text, re.S)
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
        (bars if bars is not None else pd.DataFrame(columns=["date"])).to_csv(path, index=False)
        return "ok" if bars is not None else "empty"

    tickers = us_tickers(args.tickers)
    with ThreadPoolExecutor(args.threads) as pool:
        counts = pd.Series(list(pool.map(one, tickers))).value_counts().to_dict()
    print(json.dumps({"tickers": len(tickers), **counts}))


if __name__ == "__main__":
    main()
