"""留存段 2025–2026 一次性检验：L-R7、L-R8、S-R4，对照线上规则。规则见 REGISTRY.md，跑完不再改。
用法：SHORTLAB_HOLDOUT=1 SHORTLAB_DATA=<full.parquet 所在目录> SHORTLAB_DEV=<开发段目录> \\
      python -m research.shortlab.holdout
"""

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

from research.shortlab.lab import DATA, HERE, HOLDOUT, TUNE, data, run, seg

HO = ("2025", "2026")
DEV = Path(os.environ["SHORTLAB_DEV"])


def check(t, name):
    """2017–2024 的分数必须和开发段跑出来的一致（2024-12-31 开发段没有，不比）。"""
    d = pd.read_parquet(DEV / f"lab_{name}.parquet")
    a = t[t.date <= d.date.max()].merge(d, on=["date", "code"], suffixes=("", "_d"))
    assert len(a) == len(d), (name, len(a), len(d))
    assert np.allclose(a.p, a.p_d, atol=1e-9), name


def st(g, all_days, buy=None):
    b = g[g.buy] if buy is None else g[g.buy & buy(g)]
    net = b.net.dropna()
    pos, neg = net[net > 0], net[net <= 0]
    return dict(
        all_days=all_days,
        days=g.date.nunique(),
        n=len(g),
        hit=round(g.nlim.mean(), 4),
        buyable=round(g.buy.mean(), 4),
        BH=round(g.bh.mean(), 4),
        top1=round(g[g.rk == 1].bh.mean(), 4),
        bought=len(b),
        BHb=round(b.bh.mean(), 4),
        net=round(net.mean(), 4),
        win=round((net > 0).mean(), 4),
        pl=round(pos.mean() / -neg.mean(), 2),
        loss=round(neg.mean(), 4),
    )


def main():
    assert HOLDOUT
    r = data()
    out = {}
    for name, kw in (
        ("L_v2", dict(label="nlim")),
        ("L_bh", dict(label="bh")),
        ("S_v2", dict(pool="S", label="nlim", sub=600000)),
    ):
        t = run(name, **kw)
        check(t, name)
        t = t.merge(r[["date", "code", "gap"]], on=["date", "code"], how="left")
        t.to_parquet(DATA / f"ho_{name}.parquet")
        out[name] = t
    top = lambda t: t[t.rk <= 5]  # noqa: E731
    thr_l = seg(top(out["L_bh"]), TUNE).p.quantile(0.7)
    thr_s = seg(top(out["S_v2"]), TUNE).p.quantile(0.8)
    lists = {
        "L 对照 L_v2 每天 5 只": (top(out["L_v2"]), None),
        "L_bh 每天 5 只": (top(out["L_bh"]), None),
        "L-R7": (out["L_bh"][(out["L_bh"].rk <= 3) & (out["L_bh"].p >= thr_l)], None),
        "L-R8": (
            out["L_bh"][(out["L_bh"].rk <= 3) & (out["L_bh"].p >= thr_l)],
            lambda g: (g.gap >= 0.02) & (g.gap < 0.06),
        ),
        "S 对照 S_v2 每天 5 只": (top(out["S_v2"]), None),
        "S-R4": (top(out["S_v2"])[top(out["S_v2"]).p >= thr_s], None),
    }
    res = dict(name="holdout_2025_2026", thr_L=round(thr_l, 4), thr_S=round(thr_s, 4), rows={})
    for k, (g, buy) in lists.items():
        g = seg(g, HO)
        g = g[g.bh.notna()]
        days = seg(out["L_bh"], HO).date.nunique()
        res["rows"][k] = st(g, days, buy) | {
            "by_year": {y: st(x, 0, buy) for y, x in g.groupby(g.date.str[:4])}
        }
    open(HERE / "registry.jsonl", "a").write(
        json.dumps(res, ensure_ascii=False, default=float) + "\n"
    )
    print("thr", res["thr_L"], res["thr_S"])
    for k, v in res["rows"].items():
        by = v.pop("by_year")
        print(k, v)
        for y, x in by.items():
            print("   ", y, {c: x[c] for c in ("days", "n", "BH", "bought", "BHb", "net", "win")})


if __name__ == "__main__":
    main()
