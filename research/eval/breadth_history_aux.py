"""宽度补数的附表：股指期货各合约基差、融资余额（研究用，本地运行）。"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path

import pandas as pd

from research.data.breadth import _contract_expiry

SPOT = {"IF": "hs300", "IH": "sz50", "IC": "zz500", "IM": "zz1000"}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--amr", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    cal = pd.read_csv(a.out / "calendar.csv")["date"].tolist()
    spot = pd.read_csv(a.amr / "breadth_full.csv").set_index("date")
    rows = []
    for f in sorted((a.amr / "fut").glob("*.parquet")):
        day = f.stem
        d = pd.read_parquet(f)
        for r in d.itertuples(index=False):
            third = _contract_expiry(r.symbol)
            if third is None or day not in spot.index:
                continue
            exp = next((x for x in cal if x >= third.isoformat()), None)
            s = spot.at[day, SPOT[r.product]]
            days = None if exp is None else (
                dt.date.fromisoformat(exp) - dt.date.fromisoformat(day)).days
            rows.append({
                "date": day, "symbol": r.symbol, "product": r.product,
                "close": r.close, "settle": r.settle, "volume": r.volume,
                "open_interest": r.open_interest, "spot": s,
                "expiry": exp or "", "expiry_third_friday": third.isoformat(),
                "days_to_expiry": days,
                "basis_settle": r.settle - s if pd.notna(r.settle) else None,
                "basis_settle_pct": (r.settle / s - 1) * 100
                if pd.notna(r.settle) and s > 0 else None,
            })
    fut = pd.DataFrame(rows)
    fut.to_csv(a.out / "futures_basis.csv", index=False)
    m = pd.read_csv(a.amr / "margin_full.csv")
    m.to_csv(a.out / "margin_total.csv", index=False)
    meta = {
        "futures_basis": {
            "rows": len(fut), "first": fut["date"].min(),
            "last": fut["date"].max(), "days": fut["date"].nunique(),
            "sha256": sha(a.out / "futures_basis.csv"),
            "source": "中金所日统计（2026-11-18 及之前为当日抓取，之后为 2026-12-15 补抓）；现指为同日收盘",
            "expiry_rule": "第三个周五，非交易日顺延到下一交易日；晚于日历末日的留空",
            "source_published_at": "unknown",
        },
        "margin_total": {
            "rows": len(m), "first": m["date"].min(), "last": m["date"].max(),
            "sha256": sha(a.out / "margin_total.csv"),
            "scope": "沪深合计，没有分交易所的原始值",
            "units": {"RZYE": "元", "RZMRE": "元", "LTSZ": "元"},
            "source_published_at": "unknown",
        },
    }
    (a.out / "aux_verification.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=1))
    print(json.dumps(meta, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
