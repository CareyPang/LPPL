import os, sys; sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
import numpy as np, pandas as pd
from research.features.lppls_rules import _derived, rules
pd.set_option("display.width", 250); pd.set_option("display.max_rows", 500)
px = pd.read_pickle("/tmp/idx.pkl")["恒生科技"]; px.index = pd.to_datetime(px.index); cal = px.index
fut = pd.bdate_range(cal[-1], periods=400)[1:]
allcal = cal.append(fut); pos = pd.Series(np.arange(len(allcal)), index=allcal)
LOW = {"2022-03": "2022-03-15", "2022-10": "2022-10-24", "2022-10(自2021高点)": "2022-10-24", "2024-01": "2024-01-31"}
df = pd.read_parquet(os.path.join(os.path.dirname(os.path.abspath(__file__)), "anchored.parquet"))
d = _derived(df); r = rules(d)
d["box"] = r.box; d["q"] = r.box & (d.D >= 0.5); d["neg"] = d.B < 0
d["ap"] = pos.reindex(d.date).to_numpy()
d["tcp"] = d.ap + np.round(d.ahead).astype(int)
for ep, g in d.groupby("ep", sort=False):
    lowp = pos[pd.Timestamp(LOW[ep])] if ep in LOW else None
    print("\n=====", ep, "low", LOW.get(ep))
    rows = []
    for dt, h in g.groupby("date"):
        hn = h[h.neg]; hq = h[h.q]
        row = dict(asof=dt.date(), px=round(px.c[dt]), nneg=len(hn), nbox=int(h.box.sum()), nq=len(hq),
                   ahead_med=np.round(hn.ahead.median(), 0) if len(hn) else np.nan,
                   ahead_min=np.round(hn.ahead.min(), 0) if len(hn) else np.nan, ahead_max=np.round(hn.ahead.max(), 0) if len(hn) else np.nan,
                   tc_med=allcal[int(np.clip(hn.tcp.median(), 0, len(allcal) - 1))].date() if len(hn) else None,
                   tcq_med=allcal[int(np.clip(hq.tcp.median(), 0, len(allcal) - 1))].date() if len(hq) else None,
                   m=round(hn.m.median(), 2) if len(hn) else np.nan, w=round(hn.w.median(), 1) if len(hn) else np.nan, D=round(hn.D.median(), 2) if len(hn) else np.nan)
        if lowp is not None:
            row["to_low"] = int(lowp - h.ap.iloc[0])
            row["err_med"] = int(hn.tcp.median() - lowp) if len(hn) else np.nan
            row["errq"] = int(hq.tcp.median() - lowp) if len(hq) else np.nan
        rows.append(row)
    print(pd.DataFrame(rows).to_string(index=False))
