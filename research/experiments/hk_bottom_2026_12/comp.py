import pandas as pd, numpy as np, requests, os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from research.features.bottom_feats import omori
pd.set_option("display.width", 280); pd.set_option("display.max_rows", 200)
def fetch(sym):
    rows = {}; end = "2026-12-31"
    for _ in range(4):
        j = requests.get(f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={sym},day,2001-01-01,{end},2000,qfq", timeout=30).json()["data"][sym]
        d = j.get("day") or j.get("qfqday") or []
        if not d: break
        for r in d: rows[r[0]] = float(r[2])
        first = d[0][0]
        if len(d) < 2000 or first <= "2005-01-10": break
        end = (pd.Timestamp(first) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    s = pd.Series(rows).sort_index(); s.index = pd.to_datetime(s.index); return s
vh = fetch("hkVHSI"); print("VHSI", vh.index[0].date(), len(vh))
D = pd.read_pickle('/tmp/idx.pkl')
LOWS = {"恒指": ["2008-10-27", "2011-10-04", "2016-02-12", "2018-10-30", "2020-03-23", "2022-10-31", "2024-01-22"], "恒生科技": ["2022-03-15", "2022-10-24", "2024-01-31"]}
for k in ["恒指", "恒生科技"]:
    px = D[k]; px.index = pd.to_datetime(px.index); c = px.c; v = vh.reindex(c.index).ffill()
    ma250 = c.rolling(250, min_periods=200).mean(); dd = c / c.rolling(500, min_periods=120).max() - 1
    d = c.diff(); rsi = 100 - 100 / (1 + d.clip(lower=0).ewm(alpha=1/14).mean() / (-d.clip(upper=0)).ewm(alpha=1/14).mean())
    near_low = c <= c.rolling(60).min() * 1.03
    F = pd.DataFrame(index=c.index)
    F["深度"] = (dd <= -0.40) | (c / ma250 - 1 <= -0.20)
    F["恐慌高"] = v.rolling(20).max() >= 35
    F["恐慌回落"] = (v <= v.rolling(60).max() * 0.75) & (v.rolling(60).max() >= 30)
    # 背离：近 60 日低点附近，但 RSI 高于 60 日内 RSI 最低值 8 点以上
    F["强弱背离"] = near_low & (rsi >= rsi.rolling(60).min() + 8)
    vol = px.v.replace(0, np.nan); F["放量"] = vol.rolling(5).mean() / vol.rolling(250, min_periods=120).mean() >= 1.4
    om = omori(np.log(c)); col = [x for x in om.columns if "ratio" in x][0]
    F["余震衰减"] = om[col] <= 1.0
    F["止跌"] = (c > c.rolling(20).mean()) & (c.rolling(40).min() == c.rolling(250, min_periods=120).min())
    F = F.fillna(False); F["n"] = F.sum(axis=1)
    print("\n=====", k, "omori col", col)
    for lo in LOWS[k]:
        i = c.index.get_loc(pd.Timestamp(lo)); 
        w = F.iloc[max(0, i - 20):i + 21]
        print(lo, "当日:", {a: int(b) for a, b in F.iloc[i].items()}, "| 前后20日内出现过:", {a: int(w[a].any()) for a in F.columns if a != "n"}, "max n", int(w.n.max()), "VHSI", round(v.iloc[i], 1), "max20", round(v.iloc[max(0,i-20):i+1].max(), 1))
    f120 = c.shift(-120) / c - 1; mn = pd.Series([c.iloc[j:j + 121].min() / c.iloc[j] - 1 for j in range(len(c))], index=c.index)
    ok = f120.notna() & v.notna()
    print("有 VHSI 的样本起点", v.dropna().index[0].date())
    for name, s in [("全部", ok)] + [(a, F[a] & ok) for a in F.columns if a != "n"] + [(f"≥{q}项", (F.n >= q) & ok) for q in (2, 3, 4, 5)] + [("深度+恐慌回落", F["深度"] & F["恐慌回落"] & ok), ("深度+止跌", F["深度"] & F["止跌"] & ok), ("深度+恐慌高+止跌", F["深度"] & F["恐慌高"] & F["止跌"] & ok)]:
        if s.sum() == 0: print(f"  {name:12s} 0"); continue
        yrs = sorted(set(s[s].index.year))
        print(f"  {name:12s} days {int(s.sum()):5d} win120 {float((f120[s] > 0).mean()):.2f} med {float(f120[s].median()):+.3f} further_med {float(mn[s].median()):+.3f} p10 {float(mn[s].quantile(.1)):+.3f} years {yrs}")
    print("最近 30 日:"); t = F.tail(30).astype(int); t["px"] = c.tail(30).round(0); t["VHSI"] = v.tail(30).round(1); t["rsi"] = rsi.tail(30).round(0); print(t.iloc[::3].to_string())
    print("now dd", round(dd.iloc[-1], 3), "dev250", round(c.iloc[-1] / ma250.iloc[-1] - 1, 3), "VHSI max60", round(v.tail(60).max(), 1), v.tail(60).idxmax().date())
