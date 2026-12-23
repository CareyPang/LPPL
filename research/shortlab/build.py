"""建研究面板：全市场逐日文件（release breadth-history-v1）→ 特征表。

    python -m research.shortlab.build --daily <daily 目录> --calendar <calendar.csv> --out <目录>

默认只写开发段（到 2024-12-31）的 dev.parquet。留存段 2025–2026 只有带 --holdout 才写出，
并且只在 REGISTRY.md 登记了“冻结”的版本上用一次。
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from research.eval import short_term_types as stt

DEV_END = "2024-12-31"
INDUSTRY = Path("data/market/sw_industry_history.csv")


def market(r: pd.DataFrame) -> pd.DataFrame:
    """当天收盘后就知道的市场环境；N_ 开头的是次日的，只用于事后归因。"""
    days = np.array(sorted(r.date.unique()))
    r["label_date"] = r.date.map(dict(zip(days[:-1], days[1:], strict=False)))
    d = r.groupby("date").agg(
        nl=("lim", "sum"),
        nt=("touch", "sum"),
        ndn=("isdn", "sum"),
        up=("ret", lambda s: (s > 0).mean()),
    )
    d = d.join(r[r.pstreak >= 1].groupby("date").ret.mean().rename("yzt"))
    d["zb"] = 1 - d.nl / d.nt.clip(lower=1)
    d["nl_chg"] = np.log1p(d.nl) - np.log1p(d.nl.shift(1))
    d["nl5"] = np.log1p(d.nl) - np.log1p(d.nl.rolling(5).mean().shift(1))
    d["yzt3"] = d.yzt.rolling(3).mean()
    r = r.join(d[["zb", "yzt", "yzt3", "nl_chg", "nl5", "ndn", "up"]], on="date")
    return r.join(d[["nl", "yzt", "up"]].shift(-1).add_prefix("N_"), on="date")


def extra(r: pd.DataFrame) -> pd.DataFrame:
    """个股和行业的滚动特征，全部只用当天及以前。"""
    r = r.sort_values(["code", "date"]).reset_index(drop=True)
    g = r.groupby("code", sort=False)
    r["lim60"] = g.lim.transform(lambda s: s.astype(float).rolling(60, min_periods=1).sum())
    r["lim250"] = g.lim.transform(lambda s: s.astype(float).rolling(250, min_periods=1).sum())
    prev = g.lim.shift(1).fillna(False).astype(bool)
    r["_pair"], r["_pl"] = (prev & r.lim).astype(float), prev.astype(float)
    cs = r.groupby("code", sort=False)[["_pair", "_pl"]].cumsum()
    r["cont_rate"] = (cs._pair + 1) / (cs._pl + 4)
    r["upshadow"] = (1 - r.pos) * r.amp
    r["amt5r"] = r.amt / g.amt.transform(lambda s: s.rolling(5, min_periods=1).mean().shift(1))
    r["ret1p"], r["ret2p"] = g.ret.shift(1).fillna(0), g.ret.shift(2).fillna(0)
    r["vr_p"] = g.vr.shift(1)
    ind = (
        r.groupby(["date", "l2"])
        .agg(
            ind_ret=("ret", "mean"),
            ind_n=("ret", "size"),
            ind_touch=("touch", "sum"),
            _l=("lim", "sum"),
        )
        .reset_index()
        .sort_values(["l2", "date"])
    )
    ind["ind_lim_p"] = ind.groupby("l2")._l.shift(1)
    ind["ind_ret3"] = ind.groupby("l2").ind_ret.transform(
        lambda s: s.rolling(3, min_periods=1).sum()
    )
    r = r.merge(ind.drop(columns="_l"), on=["date", "l2"], how="left")
    r["ind_share"] = r.ind_lim / r.ind_n.clip(lower=1)
    r["ind_rank"] = r.groupby("date").ind_ret.rank(pct=True)
    return r


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--daily", type=Path, required=True)
    ap.add_argument("--calendar", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--holdout", action="store_true")
    ap.add_argument("--jobs", type=int, default=8)
    a = ap.parse_args()
    r = stt.load(a.daily, a.calendar, INDUSTRY, a.jobs)
    r = extra(market(r[(r.date >= stt.START) & (r.pct < 0.15)].copy()))
    a.out.mkdir(parents=True, exist_ok=True)
    r[r.date <= DEV_END].to_parquet(a.out / "dev.parquet")
    if a.holdout:
        r.to_parquet(a.out / "full.parquet")
    print(len(r), r.date.min(), r.date.max())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
