import pandas as pd, numpy as np
pd.set_option("display.width", 250)
D = pd.read_pickle('/tmp/idx.pkl')
def bottoms(c, W=250):
    out = []
    for i in range(W, len(c)):
        lo, hi = max(0, i - W), min(len(c), i + W + 1)
        if c.iloc[i] == c.iloc[lo:hi].min() and c.iloc[i] / c.iloc[max(0, i - 500):i + 1].max() - 1 <= -0.2 and i + W < len(c):
            out.append(i)
    return out
for k in ["恒指", "恒生科技", "上证", "沪深300", "科创50"]:
    px = D[k]; px.index = pd.to_datetime(px.index); c = px.c
    ma250 = c.rolling(250).mean(); dd = c / c.rolling(500, min_periods=120).max() - 1
    d = c.diff(); rsi = 100 - 100 / (1 + d.clip(lower=0).rolling(70).mean() / (-d.clip(upper=0)).rolling(70).mean())
    rows = []
    for i in bottoms(c):
        pk = c.iloc[max(0, i - 500):i + 1].idxmax(); ip = c.index.get_loc(pk)
        seg = c.iloc[max(0, i - 125):i + 126]; z = seg[seg <= c.iloc[i] * 1.05]
        zs, ze = c.index.get_loc(z.index[0]), c.index.get_loc(z.index[-1])
        # 首次进入 5% 区间之后，价格最后一次回到区间内的时间；以及站稳（之后不再回到 +5% 内）
        rows.append(dict(low=c.index[i].date(), px=round(c.iloc[i]), peak=pk.date(), dd=round(dd.iloc[i], 3), fall_days=i - ip,
                         zone_days=ze - zs + 1, before=i - zs, after=ze - i, dev250=round(c.iloc[i] / ma250.iloc[i] - 1, 3), rsi70=round(rsi.iloc[i], 0),
                         r120=round(c.iloc[min(i + 120, len(c) - 1)] / c.iloc[i] - 1, 3)))
    print("\n", k); print(pd.DataFrame(rows).to_string(index=False))
    # 当前
    i = len(c) - 1; lo_i = c.iloc[-250:].idxmin(); il = c.index.get_loc(lo_i); pk = c.iloc[-500:].idxmax(); ip = c.index.get_loc(pk)
    z = c.iloc[ip:][c.iloc[ip:] <= c[lo_i] * 1.05]
    print("now", c.index[-1].date(), round(c.iloc[-1]), "peak", pk.date(), round(c[pk]), "low", lo_i.date(), round(c[lo_i]), "dd_at_low", round(c[lo_i] / c[pk] - 1, 3),
          "fall_days", il - ip, "zone first", z.index[0].date(), "zone_days so far", i - c.index.get_loc(z.index[0]) + 1, "dev250", round(c.iloc[-1] / ma250.iloc[-1] - 1, 3), "rsi70", round(rsi.iloc[-1]), "now/low", round(c.iloc[-1] / c[lo_i] - 1, 3))
    # 指标触发后的结果
    if k in ("恒指", "上证", "沪深300"):
        f120 = c.shift(-120) / c - 1; mn = pd.Series([c.iloc[j:j + 121].min() / c.iloc[j] - 1 for j in range(len(c))], index=c.index)
        for name, sig in [("dd<=-30%", dd <= -0.30), ("dd<=-40%", dd <= -0.40), ("dev250<=-15%", c / ma250 - 1 <= -0.15), ("dev250<=-20%", c / ma250 - 1 <= -0.20), ("rsi70<=40", rsi <= 40), ("all", pd.Series(True, index=c.index))]:
            s = sig & f120.notna()
            ev = (s & ~s.shift(1, fill_value=False)).sum()
            print(f"  {name:14s} days {int(s.sum()):5d} episodes {int(ev):3d} win120 {float((f120[s] > 0).mean()):.2f} med120 {float(f120[s].median()):+.3f} med_further_drop {float(mn[s].median()):+.3f} p10_drop {float(mn[s].quantile(.1)):+.3f}")
