"""宽度补数的在册只数对账（研究用，本地运行）。

每年最后一个交易日：逐股文件里有行的只数，对比沪深交易所官网当日的 A 股挂牌只数；
另把交易状态为停牌的行和成交额为零的行逐行对一遍。
官方只数由 --official 给出（深交所“证券类别统计”、上交所“每日概况”，抓取脚本不入库）。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--official", type=Path, required=True)
    a = ap.parse_args()
    off = {r["date"]: r for r in json.loads(a.official.read_text())}
    sh = {d: 0 for d in off}
    sz = {d: 0 for d in off}
    both = only_status = only_amount = 0
    files = sorted((a.out / "daily").glob("*.csv"))
    want = set(pd.read_csv(a.out / "roster.csv")["code"])
    have = {f.stem for f in files}
    if have != want:
        raise SystemExit(f"逐股文件与 roster.csv 不一致：缺 {len(want - have)} 只，"
                         f"多 {len(have - want)} 只；先解开 Release 附件再对账")
    for f in files:
        d = pd.read_csv(f, usecols=["date", "amount", "tradestatus"])
        side = sh if f.name.startswith("sh.") else sz
        for day in set(d["date"]) & set(off):
            side[day] += 1
        halted = d["tradestatus"] == 0
        zero = d["amount"].fillna(0) <= 0
        both += int((halted & zero).sum())
        only_status += int((halted & ~zero).sum())
        only_amount += int((~halted & zero).sum())
    rows = []
    for day, r in sorted(off.items()):
        z, s = r.get("szse") or {}, r.get("sse") or {}
        sz_off = sum(v for k, v in z.items()
                     if k in ("主板A股", "中小板", "创业板", "创业板A股")) or None
        sh_off = (s["01"] + s["03"]) if "01" in s else None
        rows.append({
            "date": day, "file_sh": sh[day], "official_sh": sh_off,
            "diff_sh": None if sh_off is None else sh[day] - sh_off,
            "file_sz": sz[day], "official_sz": sz_off,
            "diff_sz": None if sz_off is None else sz[day] - sz_off})
    out = pd.DataFrame(rows)
    for c in ("official_sh", "diff_sh", "official_sz", "diff_sz"):
        out[c] = out[c].astype("Int64")
    out.to_csv(a.out / "census_reconcile.csv", index=False)
    (a.out / "census_verification.json").write_text(json.dumps({
        "official_source": {
            "szse": "深交所 证券类别统计（1803_sczm），主板 A 股 + 中小板 + 创业板",
            "sse": "上交所 每日概况（MRGK），主板 A 股 + 科创板；"
                   "该接口 2021 年之前的日期不返回数据，留空",
            "fetched_at": "2026-12-15", "source_published_at": "unknown"},
        "suspension_vs_zero_amount": {
            "halted_and_zero_amount_rows": both,
            "halted_but_has_amount_rows": only_status,
            "trading_but_zero_amount_rows": only_amount},
    }, ensure_ascii=False, indent=1))
    print(out.to_string())


if __name__ == "__main__":
    main()
