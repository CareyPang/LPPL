import os, sys; sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
import numpy as np, pandas as pd
from research.features.lppls_rules import _derived, rules
pd.set_option("display.width", 250); pd.set_option("display.max_rows", 500)
px = pd.read_pickle("/tmp/idx.pkl")["恒生科技"]; px.index = pd.to_datetime(px.index); cal = px.index
allcal = cal.append(pd.bdate_range(cal[-1], periods=400)[1:]); pos = pd.Series(np.arange(len(allcal)), index=allcal)
df = pd.read_parquet(os.path.join(os.path.dirname(os.path.abspath(__file__)), "scan_恒生科技.parquet")); df["date"] = pd.to_datetime(df.date)
d = _derived(df); r = rules(d); d["q"] = r.box & (d.D >= 0.5)
d["tcp"] = pos.reindex(d.date).to_numpy() + np.round(d.ahead).astype(int)
g = d.groupby("date")
out = pd.DataFrame({"px": px.c.reindex(g.size().index).round(0), "nwin": g.size(), "nq": g.q.sum()})
out["conf"] = (out.nq / out.nwin).round(3)
med = d[d.q].groupby("date").tcp.median()
out["tc_med"] = [allcal[int(med[x])].date() if x in med.index else None for x in out.index]
fwd = px.c.shift(-60).reindex(out.index) / px.c.reindex(out.index) - 1
mn = pd.Series([px.c.iloc[cal.get_loc(x):cal.get_loc(x) + 61].min() / px.c[x] - 1 for x in out.index], index=out.index)
out["fwd60"] = fwd.round(3); out["minfwd60"] = mn.round(3)
print("conf quantiles", out.conf.quantile([.5, .8, .9, .95, .99]).round(3).to_dict(), "n", len(out))
thr = out.conf.quantile(0.9)
print("thr90", thr)
print(out[out.conf >= thr].to_string())
print("all dates fwd60 mean", out.fwd60.mean().round(3), "signal fwd60 mean", out[out.conf >= thr].fwd60.mean().round(3), "nonsignal", out[out.conf < thr].fwd60.mean().round(3))
for lo in ["2022-03-15", "2022-10-24", "2024-01-31"]:
    print(lo); print(out[(out.index > pd.Timestamp(lo) - pd.Timedelta(days=75)) & (out.index < pd.Timestamp(lo) + pd.Timedelta(days=20))].to_string())
print(out.tail(12).to_string())
last = d[d.date == d.date.max()]
print(last[["n", "ahead", "m", "w", "D", "B", "r2", "q"]].round(2).to_string())
