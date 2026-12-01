"""lppls_stock_screen_v1 的港股日线：Yahoo 日线，一只股票一次请求、一个 CSV（可续跑）。

Yahoo 条款禁止未经许可的自动抓取；用户已知悉并同意，要求限速限量：单线程、请求间隔 2 秒、只取可卖空名单里
港元计价的普通股。被限流或拒绝（401/403/429）就整体停下，不重试、不换办法。数据不进仓库。
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import requests

URL = "https://query2.finance.yahoo.com/v8/finance/chart/{}"
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"}
FIRST_DATE, LAST_DATE, PAUSE = "2011-01-01", "2025-09-30", 2.0  # 登记：2025-10 之后的数据留作复验
REFUSED = (401, 403, 429)


def hk_codes(path: Path) -> list[str]:
    table = pd.read_csv(path, skiprows=4, index_col=False)
    keep = table[(table.Type == "EQTY") & (table.Currency == "HKD")]
    return sorted(f"{int(code):04d}.HK" for code in keep["Stock Code"])


def _stamp(day: str) -> int:
    return int(datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=UTC).timestamp())


def fetch(symbol: str) -> pd.DataFrame | None:
    """没有这只股票返回 None；被拒绝抛 PermissionError；其余异常抛错，不当成“没有数据”。"""
    params = {"interval": "1d", "events": "div,split", "period1": _stamp(FIRST_DATE), "period2": _stamp(LAST_DATE) + 86400}
    response = requests.get(URL.format(symbol), params=params, headers=HEADERS, timeout=30)
    if response.status_code in REFUSED:
        raise PermissionError(f"Yahoo 返回 {response.status_code}")
    if response.status_code == 404 or (response.status_code == 400 and "Data doesn't exist" in response.text):
        return None  # 400 且写明区间内没有数据：2025-09-30 之后才上市
    response.raise_for_status()
    chart = response.json()["chart"]["result"][0]
    stamps = chart.get("timestamp")
    if not stamps:
        return None
    quote = chart["indicators"]["quote"][0]
    offset = chart["meta"].get("gmtoffset") or 0
    bars = pd.DataFrame({
        "date": [datetime.fromtimestamp(t + offset, UTC).strftime("%Y-%m-%d") for t in stamps],
        "open": quote["open"], "close": quote["close"], "volume": quote["volume"],
        "adj": chart["indicators"]["adjclose"][0]["adjclose"],
    }).dropna(subset=["close", "adj"])
    bars = bars[(bars.date <= LAST_DATE) & (bars.volume.fillna(0) > 0)].drop_duplicates("date")
    bars["amount"] = bars.close * bars.volume
    return bars.reset_index(drop=True) if len(bars) else None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int, help="本次最多取多少只")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    counts = {"have": 0, "ok": 0, "empty": 0, "error": 0}
    todo = [s for s in hk_codes(args.list) if not (args.out / f"{s}.csv").exists()]
    counts["have"] = len(hk_codes(args.list)) - len(todo)
    for symbol in todo[:args.limit]:
        try:
            bars = fetch(symbol)
        except PermissionError as refused:
            print(json.dumps({**counts, "stopped": f"{symbol}: {refused}"}, ensure_ascii=False), flush=True)
            raise SystemExit(2) from refused
        except (requests.RequestException, ValueError, KeyError, TypeError, IndexError):
            counts["error"] += 1
            time.sleep(PAUSE)
            continue
        path = args.out / f"{symbol}.csv"
        (bars if bars is not None else pd.DataFrame(columns=["date"])).to_csv(path.with_suffix(".tmp"), index=False)
        path.with_suffix(".tmp").rename(path)
        counts["ok" if bars is not None else "empty"] += 1
        time.sleep(PAUSE)
    print(json.dumps(counts), flush=True)


if __name__ == "__main__":
    main()
