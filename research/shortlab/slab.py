"""首板候选（S）专用的迭代工具：和 lab.run 同一套逐年滚动重拟合，多了三件事——
1. tune()：只读 2022-12-31 以前的数据，只出调参段数字，不写登记表（不算看验证段）；
2. 多个随机种子取平均、训练样本按年份加权、自定义特征；
3. gate()：名单后处理（分数门槛、环境门槛），门槛值只用调参段的分数算。
final() 才会算验证段，并往 registry.jsonl 追加一行。"""

import json
import sys
import time

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier

from research.shortlab import lab
from research.shortlab.lab import HERE, TUNE, VAL, X1, m, seg

TUNE_END = "2022-12-31"
KEEP_COLS = ["date", "code", "touch", "pstreak", "nlim", "buy", "bh", "net", "amt"]
GBM = dict(
    max_iter=200,
    learning_rate=0.06,
    max_leaf_nodes=15,
    min_samples_leaf=200,
    l2_regularization=1.0,
)


def pool(tune_only, pre=None):
    r = lab.data()
    assert not [c for c in r.columns if c.startswith("N_") and c in KEEP_COLS]
    if tune_only:
        r = r[r.date <= TUNE_END]
    p = r[~r.lim & ~r.isdn]
    if pre is not None:
        p = p[pre(p)]
    return p.sort_values("date")


def score(p, X=X1, label="nlim", sub=600000, gbm=None, seeds=(0,), keep=30, decay=None, cols=()):
    """逐年滚动：检验年 k 的模型只用标签日早于 k 年第一天的样本。"""
    xa = X(p, "S").astype("float32")
    assert not [c for c in xa.columns if c.startswith("N_")]
    yr = p.date.str[:4]
    lab_d, dt, y = p.label_date.to_numpy(), p.date.to_numpy(), p[label].to_numpy()
    ok = np.isfinite(y)
    out = []
    for k in sorted(yr[yr >= str(lab.FIRST_YEAR)].unique()):
        te = (yr == k).to_numpy()
        start = dt[te].min()
        idx = np.flatnonzero(ok & (lab_d < start))
        assert lab_d[idx].max() < start
        q = np.zeros(te.sum())
        for s in seeds:
            ix = idx
            if sub and len(ix) > sub:
                ix = np.random.default_rng(s).choice(ix, sub, replace=False)
            w = None
            if decay:
                w = decay ** (int(k) - 1 - yr.to_numpy()[ix].astype(int))
            xt = xa.iloc[ix]
            mu, sd = xt.mean(), xt.std().replace(0, 1)  # 和 lab.run 一样先标准化，基线才能逐位对上
            mdl = HistGradientBoostingClassifier(**(GBM | (gbm or {})), random_state=s)
            mdl.fit((xt - mu) / sd, y[ix].astype(int), sample_weight=w)
            q += mdl.predict_proba((xa[te] - mu) / sd)[:, 1] / len(seeds)
        t = p[te][KEEP_COLS + list(cols)].assign(p=q)
        out.append(
            t.sort_values(["date", "p", "amt"], ascending=[True, False, False])
            .groupby("date")
            .head(keep)
        )
    t = pd.concat(out)
    t["rk"] = t.groupby("date").cumcount() + 1
    return t


def stats(g, all_days):
    """名单 g（已经是最终出手的那些）的全套数字：出手天数、只数、BH、收益、胜率、分年。"""
    out = m(g) | {"all_days": all_days}
    out["top1"] = m(g[g.rk == 1])
    out["by_year"] = {
        y: {"n": len(x), "days": x.date.nunique(), "BH": round(x.bh.mean(), 3),
            "net": round(x.net.mean(), 4), "win": round((x.net.dropna() > 0).mean(), 3)}
        for y, x in g.groupby(g.date.str[:4])
    }  # fmt: skip
    return out


def gate(t, q=None, env=None, n=5):
    """每天最多 n 只；q：分数不低于调参段前 n 名分数的 q 分位才出；env：{日期: 是否出手}。"""
    g = t[t.rk <= n]
    if q is not None:
        g = g[g.p >= seg(g, TUNE).p.quantile(q)]
    if env is not None:
        g = g[g.date.map(env).fillna(False).astype(bool)]
    return g


def tune(name, t, g=None):
    """只出调参段数字。t 必须来自 pool(tune_only=True)。"""
    assert t.date.max() <= TUNE_END
    g = t[t.rk <= 5] if g is None else g
    s = stats(g, t.date.nunique())
    by = " ".join(f"{y[2:]}:{v['BH']:.3f}/{v['net'] * 100:+.2f}" for y, v in s["by_year"].items())
    print(
        f"{name:22s} n={s['n']:5d} days={s['days']:4d}/{s['all_days']} BH={s['BH']:.4f} "
        f"top1={s['top1'].get('BH', float('nan')):.4f} net={s['net'] * 100:+.2f}% win={s['win']:.3f} | {by}"
    )
    sys.stdout.flush()
    return s


def final(name, t, g=None, note="", t0=None):
    """登记一轮：算调参段和验证段，追加到 registry.jsonl。每调用一次 = 看一次验证段。"""
    g = t[t.rk <= 5] if g is None else g
    res = dict(name=name, pool="S", label="nlim", model="gbm", note=note,
               sec=round(time.time() - t0) if t0 else 0)  # fmt: skip
    for nm, s in (("tune", TUNE), ("val", VAL)):
        x = seg(g, s)
        res[nm] = {"top5": m(x), "top3": m(x[x.rk <= 3]), "top1": m(x[x.rk == 1])}
        res[nm]["by_year"] = {y: round(v.bh.mean(), 3) for y, v in x.groupby(x.date.str[:4])}
        res[nm]["detail"] = stats(x, seg(t, s).date.nunique())
    for q in (0.5, 0.8, 0.9):  # 和 lab.evaluate 同一口径，tab.py 要用
        thr = seg(g, TUNE).p.quantile(q)
        v = seg(g, VAL)
        res["val"][f"thr{q}"] = m(v[v.p >= thr]) | {"all_days": seg(t, VAL).date.nunique()}
    open(HERE / "registry.jsonl", "a").write(json.dumps(res, ensure_ascii=False, default=float) + "\n")
    d = res["val"]["detail"]
    print(f"== {name} {note}")
    for nm in ("tune", "val"):
        d = res[nm]["detail"]
        print(f"   {nm}: n={d['n']} days={d['days']}/{d['all_days']} BH={d['BH']} top1={d['top1'].get('BH')} "
              f"net={d['net']} win={d['win']}")  # fmt: skip
        print("      ", d["by_year"])
    sys.stdout.flush()
    return res
