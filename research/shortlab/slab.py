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
    r = extend(lab.data())
    if tune_only:
        r = r[r.date <= TUNE_END]
    p = r[~r.lim & ~r.isdn].copy()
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


def refilter(t, f):
    """模型不变，只在满足 f 的票里重新排名次（t 要用足够大的 keep 算出来）。"""
    s = t[f(t)].copy()
    s["rk"] = s.groupby("date").cumcount() + 1
    return s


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
        top = t[t.rk <= 5]  # 分位数在没过门槛的前 5 名上算，不然带门槛的版本会被筛两遍
        thr = seg(top, TUNE).p.quantile(q)
        v = seg(top, VAL)
        res["val"][f"thr{q}"] = m(v[v.p >= thr]) | {"all_days": seg(t, VAL).date.nunique()}
    t.to_parquet(lab.DATA / f"slab_{name}.parquet")
    open(HERE / "registry.jsonl", "a").write(
        json.dumps(res, ensure_ascii=False, default=float) + "\n"
    )
    d = res["val"]["detail"]
    print(f"== {name} {note}")
    for nm in ("tune", "val"):
        d = res[nm]["detail"]
        print(f"   {nm}: n={d['n']} days={d['days']}/{d['all_days']} BH={d['BH']} top1={d['top1'].get('BH')} "
              f"net={d['net']} win={d['win']}")  # fmt: skip
        print("      ", d["by_year"])
    sys.stdout.flush()
    return res


FUTURE = {"nxt", "open_lim", "gap", "nlim", "ntouch", "x2", "x3", "x5", "x10", "m2", "m3", "m5", "m10",
          "label_date", "exit_date", "buy", "bh", "net", "win", "N_nl", "N_yzt", "N_up"}  # fmt: skip


def extend(r):
    """加在面板上的个股特征，全部只用信号日当天及以前的日线，收盘后已知。只算一次。"""
    if "vol20" in r:
        return r
    r.sort_values(["code", "date"], inplace=True, kind="stable")
    r.reset_index(drop=True, inplace=True)
    g = r.groupby("code", sort=False)

    def roll(c, k, f):
        return getattr(g[c].rolling(k, min_periods=1), f)().reset_index(level=0, drop=True)

    r["vol20"] = roll("ret", 20, "std").fillna(0)
    r["vol60"] = roll("ret", 60, "std").fillna(0)
    r["maxret20"] = roll("ret", 20, "max")
    r["minret20"] = roll("ret", 20, "min")
    r["amp20"] = roll("amp", 20, "mean")
    r["age"] = g.cumcount()  # 进入面板以来的交易日数（上市满 120 日才进面板）
    r["hret"] = r.lowret + r.amp  # 当天最高价相对昨收
    r["co"] = (1 + r.ret) / (1 + r.openret) - 1  # 收盘相对开盘
    r["hi_gap"] = r.pct - r.hret  # 最高价离涨停还差多少
    r["touch20"] = roll("touch", 20, "sum")
    r["_upd"] = (r.ret > 0).astype(float)
    r["up5"] = roll("_upd", 5, "sum")
    r["amt60r"] = r.amt / roll("amt", 60, "mean")
    d = r.groupby("date")
    for c in ("ret", "vr", "r5", "r20", "amt5r"):
        r[f"{c}_rk"] = d[c].rank(pct=True)  # 当天全市场截面名次
    r["ret_ind_rk"] = r.groupby(["date", "l2"]).ret.rank(pct=True)  # 当天同行业内涨幅名次
    r["ret_ind_ex"] = r.ret - r.ind_ret  # 相对同行业平均
    return r


def add_float(p):
    """流通市值和换手率。股本只取信号日所在月份的上一个月（floatcap.py：上月成交量 ÷ 上月换手率），
    信号日收盘后已知；当月的增发、解禁要到下个月才反映。取不到的留空。"""
    fs = pd.read_parquet(lab.DATA / "fshare.parquet")
    ym = pd.PeriodIndex(fs.ym, freq="M") + 1  # 上月的股本给下个月用
    fs = fs.assign(ym=ym.astype(str)).set_index(["code", "ym"]).fshare
    key = pd.MultiIndex.from_arrays([p.code, p.date.str[:7]])
    p["fshare"] = fs.reindex(key).to_numpy()
    p["fmc"] = p.fshare * p.close
    p["turn"] = p.amt / p.fmc
    return p


def X3(d, _pool="S"):
    """X1 + 流通市值、当天换手率、换手率的当天截面名次（在候选池内排）。"""
    x = X1(d, "S")
    x["lfmc"] = np.log(d.fmc.clip(1e8, 1e13))
    x["lturn"] = np.log(d.turn.clip(1e-4, 1))
    x["turn_rk"] = d.groupby("date").turn.rank(pct=True)
    return x


def X2(d, _pool="S", groups=("vol", "shape", "rank", "hist")):
    """X1 + 新特征组。每一列都是信号日收盘后已知。"""
    x = X1(d, "S")
    add = {}
    if "vol" in groups:  # 波动
        add |= {"vol20": d.vol20, "vol60": d.vol60, "amp20": d.amp20.fillna(0),
                "retz": (d.ret / d.vol20.clip(0.005)).clip(-10, 10)}  # fmt: skip
    if "shape" in groups:  # 当天 K 线形状
        add |= {"hret": d.hret.clip(-0.11, 0.11), "co": d.co.clip(-0.2, 0.2),
                "hi_gap": d.hi_gap.clip(0, 0.2), "openret": d.openret.clip(-0.11, 0.11),
                "lowret": d.lowret.clip(-0.11, 0.11)}  # fmt: skip
    if "rank" in groups:  # 截面名次
        add |= {
            k: d[k].fillna(0.5)
            for k in ("ret_rk", "vr_rk", "r5_rk", "r20_rk", "amt5r_rk", "ret_ind_rk")
        }
        add |= {"ret_ind_ex": d.ret_ind_ex.fillna(0)}
    if "hist" in groups:  # 个股历史
        add |= {"age": np.log1p(d.age), "maxret20": d.maxret20.fillna(0), "minret20": d.minret20.fillna(0),
                "touch20": d.touch20.fillna(0), "up5": d.up5.fillna(0),
                "amt60r": np.log(d.amt60r.clip(0.1, 20)).fillna(0), "d10": d.d10.clip(-0.3, 0.5).fillna(0),
                "r5p": d.r5p.clip(-0.4, 0.6).fillna(0), "vr_p": np.log(d.vr_p.clip(0.2, 10)).fillna(0),
                "ind_maxs": d.ind_maxs.fillna(0), "maxh": d.maxh, "ndn": np.log1p(d.ndn), "upr": d.up}  # fmt: skip
    assert not set(add) & FUTURE
    add = pd.DataFrame(add, index=d.index).astype(float)
    return pd.concat([x, add.loc[:, ~add.columns.isin(x.columns)]], axis=1)
