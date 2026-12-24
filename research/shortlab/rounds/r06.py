"""T1：断板反包候选池不变、买卖法固定 A / X2，只按信号日的趋势和金叉死叉分组。规则见 REGISTRY.md。

用法：SHORTLAB_DATA=... python -m research.shortlab.rounds.r06 [val]
"""

import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from research.shortlab.rounds.r05 import sim

DATA = Path(os.environ.get("SHORTLAB_DATA", "."))
END = "2024-12-31"
FLAGS = ["up20", "gc510", "bull", "above20", "macd", "macd0", "trend"]


def flags(ac: np.ndarray) -> dict[str, np.ndarray]:
    s = pd.Series(ac)
    m5, m10, m20 = (s.rolling(k, min_periods=k).mean() for k in (5, 10, 20))
    dif = s.ewm(span=12, adjust=False).mean() - s.ewm(span=26, adjust=False).mean()
    dea = dif.ewm(span=9, adjust=False).mean()
    f = dict(
        up20=m20 > m20.shift(5),
        gc510=m5 > m10,
        bull=(m5 > m10) & (m10 > m20),
        above20=s > m20,
        macd=dif > dea,
        macd0=(dif > dea) & (dif > 0),
    )
    f["trend"] = f["up20"] & f["gc510"]
    ok = (
        m20.shift(5).notna() & (np.arange(len(s)) >= 60)
    ).to_numpy()  # 均线和 MACD 都要有足够的历史
    return {k: np.where(ok, v.to_numpy(), False) for k, v in f.items()} | {"ok": ok}


if __name__ == "__main__":
    # 验证段只给调参段过线的那一行看：val 后面必须写明 池:条件，例如 val H:above20
    val = len(sys.argv) > 1 and sys.argv[1] == "val"
    only = tuple(sys.argv[2].split(":")) if val else None
    s = pd.read_parquet(DATA / "sig_px0.parquet")
    d = s[s.kind == "Draw"]
    d = d[(d.pos <= 0.6) & (d.box <= 0.4) & d.nl250.between(1, 6) & (d.wash <= -0.04)]
    d = d[(d.body <= 0.03) & d.hold_low]
    pools = {"H": s[s.kind == "H"], "Hc": s[s.kind.isin(["H", "Hc"])], "D": d}
    o = pd.read_parquet(DATA / "ohlc.parquet")
    o = o[(o.tradestatus == 1) & (o.date <= END)].sort_values("date")
    cal = sorted(o.date.unique())
    nxt = dict(zip(cal[:-1], cal[1:], strict=True))
    arr = {}
    for code, g in o[o.code.isin(set(pools["Hc"].code) | set(d.code))].groupby("code"):
        c, pc = g.close.to_numpy(float), g.preclose.to_numpy(float)
        f = np.cumprod(c / pc) / c
        up = np.round(pc * 1.1 + 1e-6, 2)
        ds = g.date.to_numpy()
        ok = np.array([i + 1 < len(ds) and nxt.get(ds[i]) == ds[i + 1] for i in range(len(ds))])
        a = (g.open.to_numpy(float) * f, g.high.to_numpy(float) * f, g.low.to_numpy(float) * f,
             c * f, c >= up - 1e-6, g.open.to_numpy(float) >= up - 1e-6, ok)  # fmt: skip
        arr[code] = (dict(zip(ds, range(len(ds)), strict=True)), a, ds, flags(c * f))
    rows = []
    segs = [("tune", "2017", "2022", "2022-12-31")] + (
        [("val", "2023", "2024", END)] if val else []
    )
    for name, p in pools.items():
        rec = []
        for date, code, bh in zip(p.date, p.code, p.bh, strict=True):
            idx, a, ds, fl = arr[code]
            T = idx[date]
            if not fl["ok"][T]:
                continue
            r = sim(a, T, 0.0, "A", "X2")
            net, used = (
                (np.nan, "") if r is None else (r[0], ds[r[1]] if r[1] < len(ds) else "9999")
            )
            rec.append(
                dict(date=date, bh=float(bh), net=net, used=used, nxt=nxt.get(date, "9999"))
                | {k: bool(fl[k][T]) for k in FLAGS}
            )
        t = pd.DataFrame(rec)
        t["y"] = t.date.str[:4]
        for seg, lo, hi, end in segs:
            m = t[(t.y >= lo) & (t.y <= hi)].copy()
            m["net"] = m.net.where(m.used <= end)  # 用到段外价格的不计收益
            m["bh"] = m.bh.where(m.nxt <= end)  # 次日落在段外的不计涨停
            for k in FLAGS:
                if seg == "val" and (name, k) != only:
                    continue
                yes, no = m[m[k]], m[~m[k]]
                yr = [
                    (g[g[k]].bh.mean() - g[~g[k]].bh.mean(), g[g[k]].net.mean() - g[~g[k]].net.mean())
                    for _, g in m.groupby("y") if g[k].sum() >= 10 and (~g[k]).sum() >= 10
                ]  # fmt: skip
                x, z = yes.net.dropna(), no.net.dropna()
                rows.append(dict(
                    pool=name, seg=seg, flag=k, n_yes=len(yes), n_no=len(no),
                    bh_yes=round(yes.bh.mean() * 100, 1), bh_no=round(no.bh.mean() * 100, 1),
                    net_yes=round(x.mean() * 100, 2), net_no=round(z.mean() * 100, 2),
                    win_yes=round((x > 0).mean() * 100, 1), win_no=round((z > 0).mean() * 100, 1),
                    pl_yes=round(x[x > 0].mean() / -x[x <= 0].mean(), 2) if len(x) > 30 else np.nan,
                    yrs_bh=f"{sum(a > 0 for a, _ in yr)}/{len(yr)}",
                    yrs_net=f"{sum(b > 0 for _, b in yr)}/{len(yr)}",
                ))  # fmt: skip
    r = pd.DataFrame(rows)
    pd.set_option("display.width", 250)
    print(r.to_string(index=False))
    r.to_csv(DATA / ("t1_val.csv" if val else "t1_tune.csv"), index=False)
