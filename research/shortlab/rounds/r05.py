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
    """a: 单只股票的数组。返回 (扣成本收益, 用到的最后一根 K 线下标)；买不到返回 None，数据不够收益为 nan。"""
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

    def nxt_open(k):  # 次日开盘卖
        return ((o[k + 1] / px - 1 - COST), k + 1) if k + 1 < n else (np.nan, n)

    if sell == "X0" and c[e] < stop:  # 买入当天收盘就破位，和 broken.py 一样次日开盘卖
        return nxt_open(e)
    for k in range(e + 1, last + 1):
        if k >= n:
            return np.nan, n
        if k == last and sell != "X1":
            return c[k] / px - 1 - COST, k
        if sell == "X1":
            dn, up = px * 0.95, px * 1.08
            if o[k] <= dn or o[k] >= up:
                return o[k] / px - 1 - COST, k
            if lo[k] <= dn:
                return -0.05 - COST, k
            if h[k] >= up:
                return 0.08 - COST, k
            if k == last:
                return c[k] / px - 1 - COST, k
        elif sell == "X5" and lo[k] <= px * 0.95:
            return min(o[k], px * 0.95) / px - 1 - COST, k
        elif sell in ("X2", "X5") and not lim[k]:
            return c[k] / px - 1 - COST, k
        elif sell == "X4" and not lim[k]:
            return nxt_open(k)
        elif sell == "X0" and c[k] < stop:
            return nxt_open(k)
    return np.nan, n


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
                (
                    g.open.to_numpy(float) * f,
                    g.high.to_numpy(float) * f,
                    g.low.to_numpy(float) * f,
                    c * f,
                    c >= up - 1e-6,
                    g.open.to_numpy(float) >= up - 1e-6,
                    ok,
                ),
                ds,
            ),
        )
    rows = []
    segs = [("tune", "2017", "2022", "2022-12-31")] + (
        [("val", "2023", "2024", END)] if val else []
    )
    for name, p in pools.items():
        res = {(b, x): [] for b in BUYS for x in SELLS}
        for date, code, gapT, streak in zip(p.date, p.code, p.gapT, p.streak, strict=True):
            idx, (a, ds) = arr[code]
            T = idx[date]
            # D 的止损位是这一波第一个涨停日的最低价，H 是最近涨停日的最低价（同 broken.py）
            stop = a[2][T - gapT - (streak - 1 if name == "D" else 0)]
            for key in res:
                r = sim(a, T, stop, *key)
                res[key].append(r if r is None else (r[0], ds[r[1]] if r[1] < len(ds) else "9999"))
        y = p.date.str[:4].to_numpy()
        for (b, x), raw in res.items():
            filled = np.array([r is not None for r in raw])
            ret = np.array([np.nan if r is None else r[0] for r in raw], dtype=float)
            used = np.array(["" if r is None else r[1] for r in raw])
            passed = False
            for seg, lo, hi, end in segs:
                if seg == "val" and not passed:  # 调参段没过门槛的不出验证段数字
                    continue
                m = (y >= lo) & (y <= hi)
                v = pd.Series(np.where(used <= end, ret, np.nan)[m])  # 用到段外价格的不计收益
                yrs = {k: g.mean() for k, g in v.groupby(y[m]) if g.notna().sum() >= 10}
                npos = sum(q > 0 for q in yrs.values())
                st = stat(v)
                if seg == "tune":
                    # X2 轮新增的买法 D/E、卖法 X4/X5 还要比 H/A/X2 的 +0.13% 高 0.3 点
                    floor = 0.43 if (b in "DE" or x in ("X4", "X5")) else 0
                    passed = st.get("net", -1) > floor and npos >= 4
                rows.append(
                    dict(
                        pool=name,
                        buy=b,
                        sell=x,
                        seg=seg,
                        sig=int(m.sum()),
                        fill=round(filled[m].mean() * 100, 1),
                    )
                    | st
                    | dict(pos_years=f"{npos}/{len(yrs)}")
                )
    r = pd.DataFrame(rows)
    pd.set_option("display.width", 200)
    print(r.to_string(index=False))
    r.to_csv(DATA / ("x1_val.csv" if val else "x1_tune.csv"), index=False)
