"""复用网站的四组日线选股，解释 B 组行业排名淘汰原因，核对同日公开选股记录。"""

import argparse
import json
from datetime import date
from pathlib import Path

import pandas as pd

from research.data import style_picks as picks
from research.eval import short_term_styles as styles


def diagnose(bars: pd.DataFrame, industry: pd.DataFrame, asof: str, published=None) -> dict:
    asof = date.fromisoformat(asof).isoformat()
    bars = bars.loc[bars.date <= asof, picks.BAR_COLS].copy()
    if asof not in set(bars.date) or bars.date.nunique() < 61:
        raise ValueError("缺少指定交易日或历史不足 61 日，不能据此判为空名单")
    if bars.duplicated(["date", "market", "code"]).any() or bars.isna().any().any():
        raise ValueError("日线有重复键或缺失字段")
    bars = bars[bars.date.isin(sorted(bars.date.unique())[-picks.KEEP_DAYS :])]
    rows = picks.select(bars, industry.sort_values(["code", "start"]), asof)
    if rows.empty:
        raise ValueError("没有可评估股票，请核实股票池和交易历史")
    codes = {
        key: sorted(rows.loc[rows[rule["flag"]], "six"].tolist())
        for key, rule in picks.RULES.items()
    }
    blocked = rows[rows.sig_b_loose & ~rows.sig_b].sort_values("six")
    details = [
        {
            "code": r.six,
            "name": r.stock_name,
            "industry": r.industry if pd.notna(r.industry) else None,
            "amount20": float(r.amt20),
            "rank": None if pd.isna(r.amt_rank) else int(r.amt_rank),
            "reason": "缺少可用行业排名" if pd.isna(r.amt_rank) else "未进入行业前列",
        }
        for r in blocked.itertuples()
    ]
    report = {
        "asof": asof,
        "version": styles.VERSION,
        "sessions": int(bars.date.nunique()),
        "eligible": len(rows),
        "rules": {
            k: {"name": picks.RULES[k]["name"], "count": len(v), "codes": v}
            for k, v in codes.items()
        },
        "B": {
            "amount_floor": styles.AMOUNT_MIN,
            "amount_pass": int((rows.amt20 >= styles.AMOUNT_MIN).sum()),
            "amount_and_shape_pass": int(rows.sig_b_loose.sum()),
            "industry_rank_limit": styles.AMOUNT_RANK,
            "blocked": details,
        },
        "comparison": None,
    }
    if published is not None:
        if (
            published["schema"] != picks.SCHEMA
            or published["version"] != styles.VERSION
            or published["asof"] != asof
        ):
            raise ValueError("公开记录和本次计算的日期、格式或版本不匹配")
        groups = published["rules"]
        if sorted(r["key"] for r in groups) != sorted(codes):
            raise ValueError("公开记录缺组或有重复组")
        diff = {}
        for rule in groups:
            k = rule["key"]
            seen = [r["code"] for r in rule["picks"]]
            if len(set(seen)) != len(seen):
                raise ValueError(f"公开记录 {k} 组存在重复代码")
            if sorted(seen) != codes[k]:
                diff[k] = {
                    "only_local": sorted(set(codes[k]) - set(seen)),
                    "only_published": sorted(set(seen) - set(codes[k])),
                }
        report["comparison"] = {"matched": not diff, "diff": diff}
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asof", required=True, help="YYYY-MM-DD")
    parser.add_argument("--bars", type=Path, required=True, help="网站 bars.parquet 或同列 CSV")
    parser.add_argument("--published", type=Path, help="同日 style_picks_latest.json")
    args = parser.parse_args(argv)
    bars = (
        pd.read_csv(args.bars, dtype={"code": str, "date": str})
        if args.bars.suffix.lower() == ".csv"
        else pd.read_parquet(args.bars)
    )
    bars["date"] = pd.to_datetime(bars.date, errors="raise").dt.strftime("%Y-%m-%d")
    bars["code"] = bars.code.astype(str).str.zfill(6)
    industry = pd.read_csv(picks.IND_HISTORY, dtype=str).merge(
        pd.read_csv(picks.IND_CODES, dtype=str), on="ind", how="left"
    )
    published = (
        json.loads(args.published.read_text(encoding="utf-8-sig")) if args.published else None
    )
    report = diagnose(bars, industry, args.asof, published)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return 1 if report["comparison"] and not report["comparison"]["matched"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
