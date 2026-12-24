"""迭代台：每轮一个配置，逐年滚动重拟合，按 调参段 2017–2022 / 验证段 2023–2024 报告。
主指标 BH = 名单里“次日开盘买得到且当天涨停”的比例。结果追加到 registry.jsonl。"""

import json
import os
import sys
import time
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.linear_model import LogisticRegression

warnings.filterwarnings("ignore")
COST = 0.003
FIRST_YEAR = 2017
DATA = Path(os.environ.get("SHORTLAB_DATA", "."))
HERE = Path(__file__).parent


def X0(d, pool):
    if pool == "L":
        return pd.DataFrame(
            {
                "s2": d.streak == 2,
                "s3": d.streak == 3,
                "s4": d.streak >= 4,
                "oneword": d.oneword,
                "lind": np.log1p(d.ind_lim),
                "s2lind": (d.streak >= 2) * np.log1p(d.ind_lim),
                "shrink": d.vr < 0.8,
                "lvr": np.log(d.vr.clip(0.2, 10)).fillna(0),
                "top": d.streak >= d.maxh,
                "openret": d.openret,
                "lowret": d.lowret,
                "lnl": np.log1p(d.nlim_d),
                "cnt10": d.limcnt10.fillna(0),
                "r20": d.r20.clip(-0.5, 2).fillna(0),
            }
        ).astype(float)
    return pd.DataFrame(
        {
            "touch": d.touch,
            "ret": d.ret.clip(-0.1, 0.1),
            "ret7": d.ret >= 0.07,
            "ret5": d.ret.between(0.05, 0.07),
            "pos": d.pos,
            "lvr": np.log(d.vr.clip(0.2, 10)).fillna(0),
            "amp": d.amp.clip(0, 0.2),
            "pst": d.pstreak >= 1,
            "pst2": d.pstreak >= 2,
            "cnt10": d.limcnt10.fillna(0),
            "lim20": d.lim20.fillna(0),
            "t10": d.touch10.fillna(0),
            "ll5": d.lastlim.between(1, 5),
            "ll10": d.lastlim.between(6, 10),
            "lind": np.log1p(d.ind_lim),
            "lnl": np.log1p(d.nlim_d),
            "r5": d.r5.clip(-0.4, 0.6).fillna(0),
            "r20": d.r20.clip(-0.5, 2).fillna(0),
            "d5": d.d5.clip(-0.2, 0.3).fillna(0),
            "d20": d.d20.clip(-0.3, 0.5).fillna(0),
            "nh": d.nh120,
            "lamt": np.log(d.amt.clip(1e6)),
            "lpx": np.log(d.close.clip(0.5, 500)),
            "touch_ind": d.touch * np.log1p(d.ind_lim),
        }
    ).astype(float)


def X1(d, pool):
    x = X0(d, pool)
    add = pd.DataFrame(
        {
            "lim60": d.lim60,
            "lim250": d.lim250,
            "cont_rate": d.cont_rate,
            "upshadow": d.upshadow,
            "amt5r": np.log(d.amt5r.clip(0.1, 20)).fillna(0),
            "ret1p": d.ret1p.clip(-0.2, 0.2),
            "ret2p": d.ret2p.clip(-0.2, 0.2),
            "ind_ret": d.ind_ret.fillna(0),
            "ind_ret3": d.ind_ret3.fillna(0),
            "ind_lim_p": np.log1p(d.ind_lim_p.fillna(0)),
            "ind_share": d.ind_share.fillna(0),
            "ind_rank": d.ind_rank.fillna(0.5),
            "ind_touch": np.log1p(d.ind_touch.fillna(0)),
            "zb": d.zb.fillna(0.3),
            "yzt": d.yzt.fillna(0),
            "yzt3": d.yzt3.fillna(0),
            "nl_chg": d.nl_chg.fillna(0),
            "nl5": d.nl5.fillna(0),
            "m20": d.m20.fillna(0),
            "amt_rank": np.log(d.amt_rank.clip(1, 6000)),
            "lamt": np.log(d.amt.clip(1e6)),
            "lpx": np.log(d.close.clip(0.5, 500)),
            "d60": d.d60.clip(-0.5, 1).fillna(0),
            "dd20": d.dd20.fillna(0),
            "nh": d.nh120,
            "streak": d.streak,
            "pstreak": d.pstreak,
            "lastlim": d.lastlim.clip(0, 60),
            "pos": d.pos,
            "amp": d.amp.clip(0, 0.25),
            "ret": d.ret.clip(-0.11, 0.11),
        },
        index=d.index,
    ).astype(float)
    return pd.concat([x, add.loc[:, ~add.columns.isin(x.columns)]], axis=1)


TUNE = ("2017", "2022")
VAL = ("2023", "2024")
HOLDOUT = os.environ.get("SHORTLAB_HOLDOUT") == "1"
DEV_END = "9999-12-31" if HOLDOUT else "2024-12-31"
_r = None


def data():
    global _r
    if _r is None:
        if HOLDOUT:  # 只有 holdout.py 会设；留存段只验一次
            _r = pd.read_parquet(DATA / "full.parquet")
        else:
            _r = pd.read_parquet(DATA / "dev.parquet")
            assert _r.date.max() <= "2024-12-31"
        _r["buy"] = _r.nxt & ~_r.open_lim.fillna(False)
        known = _r.label_date.notna()
        # 次日停牌买不到，算没中；只有还没有次日的最后一天是未知
        _r["bh"] = ((_r.nlim == 1) & _r.buy).astype(float).where(known)
        _r["net"] = (_r.x2 - COST).where(_r.buy)
        _r["win"] = (_r.net > 0).astype(float).where(known & (_r.net.notna() | ~_r.buy))
        # 收益类标签用到买入后第二个有交易的日子的收盘价（中间停牌会顺延），按这只股票自己的日期算
        _r = _r.sort_values(["code", "date"])
        _r["exit_date"] = _r.groupby("code", sort=False).date.shift(-2)
        # 买不到的（次日停牌或开盘就涨停）在次日就知道结果，不用等卖出日
        _r["exit_date"] = _r.exit_date.where(_r.buy, _r.label_date)
        # 留存段一天都不读：买入日落在 2025 年的信号日整天去掉，卖出日落在 2025 年的不计收益
        _r = _r[_r.label_date.notna() & (_r.label_date <= DEV_END)].copy()
        _r.loc[_r.exit_date.isna(), ["net", "win"]] = np.nan
    return _r


POOLS = {"L": lambda r: r.lim, "S": lambda r: ~r.lim & ~r.isdn, "A": lambda r: ~r.isdn}


def run(
    name, pool="L", X=X1, label="bh", pre=None, keep=30, sub=None, gbm=None, model="gbm", note=""
):
    r = data()
    p = r[POOLS[pool](r)]
    if pre is not None:
        p = p[pre(p)]
    p = p.sort_values("date")
    xa = X(p, pool).astype("float32")
    yr = p.date.str[:4]
    lab = (p.exit_date if label in ("net", "win") else p.label_date).fillna("9999").to_numpy()
    dt = p.date.to_numpy()
    y = p[label].to_numpy()
    ok = np.isfinite(y)
    kw = dict(
        max_iter=200,
        learning_rate=0.06,
        max_leaf_nodes=15,
        min_samples_leaf=200,
        l2_regularization=1.0,
        random_state=0,
    ) | (gbm or {})
    out = []
    t0 = time.time()
    for k in sorted(yr[yr >= str(FIRST_YEAR)].unique()):
        te = (yr == k).to_numpy()
        start = dt[te].min()
        idx = np.flatnonzero(ok & (lab < start))
        assert lab[idx].max() < start
        if sub and len(idx) > sub:
            idx = np.random.default_rng(0).choice(idx, sub, replace=False)
        xt = xa.iloc[idx]
        mu, sd = xt.mean(), xt.std().replace(0, 1)
        if model == "reg":
            q = (
                HistGradientBoostingRegressor(**kw)
                .fit((xt - mu) / sd, np.clip(y[idx], -0.2, 0.3))
                .predict((xa[te] - mu) / sd)
            )
        elif model == "logit":
            q = (
                LogisticRegression(C=1.0, max_iter=3000)
                .fit((xt - mu) / sd, y[idx].astype(int))
                .predict_proba((xa[te] - mu) / sd)[:, 1]
            )
        else:
            q = (
                HistGradientBoostingClassifier(**kw)
                .fit((xt - mu) / sd, y[idx].astype(int))
                .predict_proba((xa[te] - mu) / sd)[:, 1]
            )
        t = p[te][
            [
                "date",
                "code",
                "lim",
                "oneword",
                "streak",
                "pstreak",
                "touch",
                "nlim",
                "buy",
                "bh",
                "net",
                "amt",
            ]
        ].assign(p=q)
        out.append(
            t.sort_values(["date", "p", "amt"], ascending=[True, False, False])
            .groupby("date")
            .head(keep)
        )
    t = pd.concat(out)
    t["rk"] = t.groupby("date").cumcount() + 1
    if HOLDOUT:  # 不写开发段的文件和登记表
        return t
    t.to_parquet(DATA / f"lab_{name}.parquet")
    res = dict(
        name=name,
        pool=pool,
        label=label,
        model=model,
        note=note,
        sec=round(time.time() - t0),
        **evaluate(t),
    )
    open(HERE / "registry.jsonl", "a").write(json.dumps(res, ensure_ascii=False) + "\n")
    show(res)
    return t


def m(g):
    if not len(g):
        return dict(n=0)
    net = g.net.dropna()
    return dict(
        n=len(g),
        days=g.date.nunique(),
        hit=round(g.nlim.mean(), 4),
        BH=round(g.bh.mean(), 4),
        buy=round(g.buy.mean(), 3),
        net=round(net.mean(), 4) if len(net) else None,
        win=round((net > 0).mean(), 3) if len(net) else None,
    )


def seg(t, s):
    return t[(t.date.str[:4] >= s[0]) & (t.date.str[:4] <= s[1])]


def evaluate(t):
    tu, va = seg(t, TUNE), seg(t, VAL)
    out = {}
    for nm, g in (("tune", tu), ("val", va)):
        out[nm] = {"top5": m(g[g.rk <= 5]), "top3": m(g[g.rk <= 3]), "top1": m(g[g.rk == 1])}
        out[nm]["by_year"] = {
            y: round(x.bh.mean(), 3) for y, x in g[g.rk <= 5].groupby(g.date.str[:4])
        }
    # 阈值只在调参段定：调参段前 5 名分数的分位数；每天最多 5 只，可以不出
    for q in (0.5, 0.8, 0.9):
        thr = tu[tu.rk <= 5].p.quantile(q)
        out["val"][f"thr{q}"] = m(va[(va.rk <= 5) & (va.p >= thr)]) | {
            "all_days": va.date.nunique()
        }
    return out


def show(res):
    print(
        f"== {res['name']} [{res['pool']} {res['label']} {res['model']}] {res['note']} ({res['sec']}s)"
    )
    for s in ("tune", "val"):
        for k, v in res[s].items():
            print("  ", s, k, v)
    sys.stdout.flush()
