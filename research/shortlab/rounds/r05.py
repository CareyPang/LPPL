"""X1：D/H 候选池不变，只换买卖法（3 买 × 4 卖）。规则见 REGISTRY.md。

用法：SHORTLAB_DATA=... python -m research.shortlab.rounds.r05 [val]
"""

import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path(os.environ.get("SHORTLAB_DATA", "."))
END, COST, HOLD = "2024-12-31", 0.003, 5
BUYS, SELLS = "ABCDE", ["X0", "X1", "X2", "X3", "X4", "X5"]


def sim(a, T, stop, buy, sell):
    """a: 单只股票的数组；返回扣成本收益，买不到返回 None，数据不够返回 nan。"""
    o, h, lo, c, lim, olim, ok = a
    e, n = T + 1, len(c)
    if e >= n or not ok[T]:
        return None
    if buy == "A":
        if olim[e]:
            return None
        px = o[e]
    elif buy == "B":
        want = c[T] * 0.97
        if lo[e] > want:
            return None
        px = min(o[e], want)
    elif buy in "DE":
        g = o[e] / c[T] - 1
        if olim[e] or g < -0.02 or (buy == "E" and g > 0.03):
            return None
        px = o[e]
    else:
        if c[e] <= h[T] or lim[e]:
            return None
        px = c[e]
    last = e + HOLD - 1 if sell != "X3" else e + 1
    for k in range(e + 1, last + 1):
        if k >= n:
            return np.nan
        if sell == "X1":
            dn, up = px * 0.95, px * 1.08
            if o[k] <= dn or o[k] >= up:
                return o[k] / px - 1 - COST
            if lo[k] <= dn:
                return -0.05 - COST
            if h[k] >= up:
                return 0.08 - COST
        elif sell == "X5" and (o[k] <= px * 0.95 or lo[k] <= px * 0.95):
            return min(o[k], px * 0.95) / px - 1 - COST
        elif sell in ("X2", "X5") and not lim[k]:
            return c[k] / px - 1 - COST
        elif sell == "X4" and not lim[k]:
            return (o[k + 1] / px - 1 - COST) if k + 1 < n else np.nan
        elif sell == "X0" and k < last and c[k] < stop:
            return (o[k + 1] / px - 1 - COST) if k + 1 < n else np.nan
        if k == last:
            return c[k] / px - 1 - COST
    return np.nan


def stat(x):
    x = x.dropna()
    if len(x) < 30:
        return dict(n=len(x))
    w, lo = x[x > 0], x[x <= 0]
    return dict(
        n=len(x),
        net=round(x.mean() * 100, 2),
        win=round((x > 0).mean() * 100, 1),
        pl=round(w.mean() / -lo.mean(), 2),
    )


if __name__ == "__main__":
    val = len(sys.argv) > 1 and sys.argv[1] == "val"
    s = pd.read_parquet(DATA / "sig_px0.parquet")
    d = s[s.kind == "Draw"]
    d = d[(d.pos <= 0.6) & (d.box <= 0.4) & d.nl250.between(1, 6) & (d.wash <= -0.04)]
    d = d[(d.body <= 0.03) & d.hold_low]
    pools = {"H": s[s.kind == "H"], "Hc": s[s.kind.isin(["H", "Hc"])], "D": d}
    o = pd.read_parquet(DATA / "ohlc.parquet")
    o = o[(o.tradestatus == 1) & (o.date <= END)].sort_values("date")
    cal = sorted(o.date.unique())
    nxt = dict(zip(cal[:-1], cal[1:], strict=True))
    need = set(pools["Hc"].code) | set(d.code)
    arr = {}
    for code, g in o[o.code.isin(need)].groupby("code"):
        c, pc = g.close.to_numpy(float), g.preclose.to_numpy(float)
        f = np.cumprod(c / pc) / c
        up = np.round(pc * 1.1 + 1e-6, 2)
        ds = g.date.to_numpy()
        ok = np.array([i + 1 < len(ds) and nxt.get(ds[i]) == ds[i + 1] for i in range(len(ds))])
        arr[code] = (
            dict(zip(ds, range(len(ds)), strict=True)),
            (
                g.open.to_numpy(float) * f,
                g.high.to_numpy(float) * f,
                g.low.to_numpy(float) * f,
                c * f,
                c >= up - 1e-6,
                g.open.to_numpy(float) >= up - 1e-6,
                ok,
            ),
        )
    rows = []
    for name, p in pools.items():
        res = {(b, x): [] for b in BUYS for x in SELLS}
        for date, code, gapT in zip(p.date, p.code, p.gapT, strict=True):
            idx, a = arr[code]
            T = idx[date]
            stop = a[2][T - gapT]
            for key in res:
                res[key].append(sim(a, T, stop, *key))
        y = p.date.str[:4].to_numpy()
        for (b, x), v in res.items():
            v = pd.Series([np.nan if r is None else r for r in v], dtype=float)
            filled = np.array([r is not None for r in res[(b, x)]])
            for seg, lo, hi in [("tune", "2017", "2022")] + (
                [("val", "2023", "2024")] if val else []
            ):
                m = (y >= lo) & (y <= hi)
                yrs = {
                    k: round(g.mean() * 100, 2)
                    for k, g in v[m].groupby(y[m])
                    if g.notna().sum() >= 10
                }
                rows.append(
                    dict(
                        pool=name,
                        buy=b,
                        sell=x,
                        seg=seg,
                        sig=int(m.sum()),
                        fill=round(filled[m].mean() * 100, 1),
                    )
                    | stat(v[m])
                    | dict(pos_years=f"{sum(q > 0 for q in yrs.values())}/{len(yrs)}")
                )
    r = pd.DataFrame(rows)
    pd.set_option("display.width", 200)
    print(r.to_string(index=False))
    r.to_csv(DATA / ("x1_val.csv" if val else "x1_tune.csv"), index=False)
