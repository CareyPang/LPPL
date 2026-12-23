"""L 名单（连板候选）迭代用的公共部分：加特征、只看调参段的试算、正式登记。

- `pool()`：当天涨停的股票，附加本会话新增的特征（全部只用信号日及以前的数据，见各列注释）。
- `fit()`：和 lab.run 一样逐年滚动重拟合（训练样本的标签日早于检验年第一天），返回全池分数。
- `tune()`：只打印调参段 2017–2022 的数字，不碰验证段，不写登记表。选参数只用它。
- `final()`：按 lab.evaluate 算调参段 + 验证段，追加到 registry.jsonl（等于看一次验证段）。
"""

import json
import time

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

from research.shortlab.lab import (
    COST,
    DATA,
    FIRST_YEAR,
    HERE,
    TUNE,
    X1,
    data,
    evaluate,
    m,
    seg,
    show,
)

KW = dict(
    max_iter=200,
    learning_rate=0.06,
    max_leaf_nodes=15,
    min_samples_leaf=200,
    l2_regularization=1.0,
    random_state=0,
)
KEEP = ["date", "code", "lim", "oneword", "streak", "pstreak", "touch", "nlim", "buy", "bh", "net",
        "amt", "gap", "x2", "nxt", "open_lim", "l2"]  # fmt: skip
_p = None


def pool():
    """涨停池 + 新特征。gap / x2 / nlim / buy / bh / net 是次日及以后的结果，只用于标签和评价。"""
    global _p
    if _p is not None:
        return _p
    r = data()
    g = r.groupby("code", sort=False)
    r["amt_p"] = g.amt.shift(1)  # 前一交易日成交额
    r["lim_p5"] = g.lim.transform(lambda s: s.astype(float).rolling(5, min_periods=1).sum())
    r["touch_p"] = g.touch.shift(1).fillna(False).astype(float)  # 前一日是否触板
    p = r[r.lim].sort_values(["date", "code"]).copy()
    up = p.pct - 0.003  # 涨停幅度的日线近似（四舍五入到分）
    # --- 封板质量的日线近似：信号日收盘后已知 ---
    p["open_lim_sig"] = (p.openret >= up).astype(float)  # 信号日开盘就在涨停价
    p["open_broke"] = ((p.openret >= up) & ~p.oneword).astype(float)  # 涨停开盘后开过板
    p["body"] = p.ret - p.openret  # 实体：开盘到收盘
    p["dip"] = p.openret - p.lowret  # 开盘后最大下探
    p["vr_chg"] = np.log((p.vr / p.vr_p).clip(0.05, 20)).fillna(0)  # 量比变化
    p["amt_chg"] = np.log((p.amt / p.amt_p).clip(0.05, 20)).fillna(0)  # 成交额比前一日
    # --- 行业内 / 全市场的连板高度名次：信号日收盘后已知（只看当天涨停的股票）---
    gi = p.groupby(["date", "l2"])
    p["ind_srank"] = gi.streak.rank(ascending=False, method="min")  # 行业内高度名次（1 = 最高）
    p["ind_istop"] = (p.streak >= p.ind_maxs).astype(float)
    p["ind_gap"] = p.ind_maxs - p.streak  # 离行业最高板差几板
    p["ind_amtshare"] = p.amt / gi.amt.transform("sum")  # 占行业涨停股成交额比例
    p["ind_amtrank"] = gi.amt.rank(ascending=False, method="min")
    gd = p.groupby("date")
    p["mkt_spct"] = gd.streak.rank(pct=True)  # 全市场涨停股里的高度分位
    p["mkt_gap"] = p.maxh - p.streak
    p = _hist(p)
    p = _env(p, r)
    _p = p
    return p


def _hist(p):
    """股性：这只股票以前每次涨停之后的结果。只统计信号日以前的涨停日——
    它们的“次日”最晚就是信号日当天，所以信号日收盘后全部已知。"""
    p = p.sort_values(["code", "date"]).copy()
    g = p.groupby("code", sort=False)
    sh = lambda col: g[col].shift(1)  # noqa: E731  上一次涨停事件
    ok = p.bh.notna().astype(float)
    p["_ok"], p["_bh"], p["_nl"] = ok, p.bh.fillna(0), p.nlim.fillna(0)
    p["_gp"], p["_by"] = p.gap.where(p.nxt).fillna(0), (p.buy & p.nxt).astype(float)
    cs = g[["_ok", "_bh", "_nl", "_gp", "_by"]].cumsum() - p[["_ok", "_bh", "_nl", "_gp", "_by"]]
    p["h_n"] = cs._ok  # 以前涨停过几次（有次日结果的）
    p["h_bh"] = (cs._bh + 0.6) / (cs._ok + 4)  # 以前涨停后“买得到且涨停”的比例（向 15% 收缩）
    p["h_nlim"] = (cs._nl + 0.9) / (cs._ok + 4)  # 以前涨停后次日涨停的比例
    p["h_buy"] = (cs._by + 3.6) / (cs._ok + 4)  # 以前涨停后次日买得到的比例
    p["h_gap"] = (cs._gp / cs._ok.clip(lower=1)).clip(-0.1, 0.1)  # 以前涨停后次日平均开盘涨幅
    p["h_last_bh"], p["h_last_gap"] = sh("bh"), sh("gap").clip(-0.11, 0.11)  # 上一次涨停后的结果
    r5 = lambda col: g[col].transform(lambda s: s.shift(1).rolling(5, min_periods=1).mean())  # noqa: E731
    p["h_bh5"], p["h_gap5"] = r5("bh"), r5("gap").clip(-0.11, 0.11)  # 最近 5 次
    p["h_maxs"] = g.streak.transform(lambda s: s.shift(1).rolling(30, min_periods=1).max()).fillna(
        0
    )
    return p.drop(columns=["_ok", "_bh", "_nl", "_gp", "_by"]).sort_values(["date", "code"])


def _env(p, r):
    """晋级环境和池内名次。"昨天涨停的股票今天怎样"在信号日收盘后已知。"""
    y = r[r.pstreak >= 1]  # 昨天涨停的股票，今天（信号日）的表现
    up = y.pct - 0.003
    y = y.assign(_bh=(y.lim & (y.openret < up)).astype(float), _l=y.lim.astype(float))
    d = y.groupby("date").agg(
        e_prom=("_l", "mean"), e_bh=("_bh", "mean"), e_open=("openret", "mean")
    )
    d["e_prom1"] = y[y.pstreak == 1].groupby("date")._l.mean()  # 一进二成功率
    d["e_prom2"] = y[y.pstreak >= 2].groupby("date")._l.mean()  # 二板以上晋级率
    d["e_bh1"] = y[y.pstreak == 1].groupby("date")._bh.mean()
    d["e_bh2"] = y[y.pstreak >= 2].groupby("date")._bh.mean()
    for c in ("e_prom", "e_bh"):
        d[c + "3"] = d[c].rolling(3, min_periods=1).mean()
        d[c + "10"] = d[c].rolling(10, min_periods=1).mean()
    p = p.join(d, on="date")
    i = y.groupby(["date", "l2"]).agg(
        i_prev=("_l", "size"), i_prom=("_l", "mean"), i_bh=("_bh", "mean")
    )
    p = p.join(i, on=["date", "l2"])
    p["i_prev"] = p.i_prev.fillna(0)
    gd = p.groupby("date")
    for c in ("amt", "vr", "r20", "lim250", "openret", "amt5r", "close", "d60", "amp"):
        p["k_" + c] = gd[c].rank(pct=True)  # 当天涨停股里的名次分位
    p["k_n"] = gd.code.transform("size")
    return p


H_COLS = ["h_n", "h_bh", "h_nlim", "h_buy", "h_gap", "h_last_bh", "h_last_gap", "h_bh5", "h_gap5", "h_maxs"]  # fmt: skip
E_COLS = ["e_prom", "e_bh", "e_open", "e_prom1", "e_prom2", "e_bh1", "e_bh2", "e_prom3", "e_prom10",
          "e_bh3", "e_bh10", "i_prev", "i_prom", "i_bh"]  # fmt: skip
K_COLS = ["k_amt", "k_vr", "k_r20", "k_lim250", "k_openret", "k_amt5r", "k_close", "k_d60", "k_amp", "k_n"]  # fmt: skip


def XC(*blocks):
    """R1 特征 + 若干特征块（缺失留给树模型自己处理）。"""
    cols = [c for b in blocks for c in b]

    def f(d, pool="L"):
        return pd.concat([X1(d, pool), d[cols].astype(float)], axis=1)

    return f


R4_COLS = ["open_lim_sig", "open_broke", "body", "dip", "vr_chg", "amt_chg", "ind_srank",
           "ind_istop", "ind_gap", "ind_amtshare", "ind_amtrank", "mkt_spct", "mkt_gap", "ind_maxs"]  # fmt: skip


def X4(d, pool="L"):
    return pd.concat([X1(d, pool), d[R4_COLS].fillna(0).astype(float)], axis=1)


def fit(X=X1, label="bh", pre=None, gbm=None, model="gbm", window=None, weight=None, seeds=(0,)):
    """逐年滚动重拟合，返回全池分数表（列 p）。window = 只用最近多少年训练。"""
    p = pool()
    if pre is not None:
        p = p[pre(p)]
    p = p.sort_values("date")
    xa = X(p, "L").astype("float32")
    yr = p.date.str[:4]
    lab, dt, y = p.label_date.to_numpy(), p.date.to_numpy(), p[label].to_numpy()
    ok = np.isfinite(y) & pd.notna(lab)
    out = []
    for k in sorted(yr[yr >= str(FIRST_YEAR)].unique()):
        te = (yr == k).to_numpy()
        start = dt[te].min()
        tr = ok & (lab < start)
        if window:
            tr &= dt >= f"{int(k) - window}-01-01"
        idx = np.flatnonzero(tr)
        assert lab[idx].max() < start
        xt = xa.iloc[idx]
        w = None if weight is None else weight(p.iloc[idx], int(k))
        q = 0
        for s in seeds:
            kw = KW | (gbm or {}) | {"random_state": s}
            if model == "reg":
                q = q + HistGradientBoostingRegressor(**kw).fit(
                    xt, np.clip(y[idx], -0.2, 0.3), sample_weight=w
                ).predict(xa[te])
            else:
                q = (
                    q
                    + HistGradientBoostingClassifier(**kw)
                    .fit(xt, y[idx].astype(int), sample_weight=w)
                    .predict_proba(xa[te])[:, 1]
                )
        out.append(p[te][KEEP].assign(p=q / len(seeds)))
    return rank(pd.concat(out))


def rank(t):
    t = t.sort_values(["date", "p", "amt"], ascending=[True, False, False]).copy()
    t["rk"] = t.groupby("date").cumcount() + 1
    return t


def tune(name, t):
    """只看调参段。"""
    tu = seg(t, TUNE)
    a, b, c = m(tu[tu.rk <= 5]), m(tu[tu.rk <= 3]), m(tu[tu.rk == 1])
    by = {y: round(x.bh.mean(), 3) for y, x in tu[tu.rk <= 5].groupby(tu.date.str[:4])}
    print(
        f"[调参段] {name:28s} 前5 BH {a['BH']:.4f} n={a['n']} 天={a['days']} 收益 {a['net'] * 100:+.2f}%"
        f" 胜率 {a['win']:.3f} | 前3 {b['BH']:.4f} | 第1 {c['BH']:.4f} {c['net'] * 100:+.2f}% | {by}",
        flush=True,
    )
    return a


def final(name, t, note, label="bh", model="gbm", extra=None):
    """正式登记：看一次验证段。"""
    t0 = time.time()
    t.to_parquet(DATA / f"lab_{name}.parquet")
    res = dict(name=name, pool="L", label=label, model=model, note=note, sec=round(time.time() - t0),
               **evaluate(t))  # fmt: skip
    if extra:
        res["extra"] = extra
    open(HERE / "registry.jsonl", "a").write(
        json.dumps(res, ensure_ascii=False, default=float) + "\n"
    )
    show(res)
    return res


def bought(g):
    """每买入一只的口径：g 是实际买入的行。"""
    if not len(g):
        return dict(n=0)
    return dict(n=len(g), days=g.date.nunique(), BHb=round(g.bh.mean(), 4),
                net=round(g.net.mean(), 4), win=round((g.net.dropna() > 0).mean(), 3))  # fmt: skip


def final_buyrule(name, t, rule, note):
    """买入规则类的轮次：名单不变，rule(行) 决定买不买。登记两种口径，看一次验证段。"""
    from research.shortlab.lab import VAL

    t = t[t.rk <= 5]
    res = dict(name=name, pool="L", label="bh", model="buyrule", note=note, sec=0)
    for nm, s in (("tune", TUNE), ("val", VAL)):
        g = seg(t, s)
        g = g[g.bh.notna()]  # 结果记缺失的信号日（2024 年最后两天）不计
        b0, b1 = g[g.buy], g[g.buy & rule(g)]
        res[nm] = {
            "listed": len(g),
            "all_days": g.date.nunique(),
            "base": bought(b0),
            "rule": bought(b1),
            "BH_listed": round(b1.bh.sum() / len(g), 4),
            "by_year_base": {y: round(x.bh.mean(), 3) for y, x in b0.groupby(b0.date.str[:4])},
            "by_year_rule": {y: round(x.bh.mean(), 3) for y, x in b1.groupby(b1.date.str[:4])},
            "by_year_net_base": {y: round(x.net.mean(), 4) for y, x in b0.groupby(b0.date.str[:4])},
            "by_year_net_rule": {y: round(x.net.mean(), 4) for y, x in b1.groupby(b1.date.str[:4])},
        }
    open(HERE / "registry.jsonl", "a").write(
        json.dumps(res, ensure_ascii=False, default=float) + "\n"
    )
    for nm in ("tune", "val"):
        for k, v in res[nm].items():
            print("  ", nm, k, v, flush=True)
    return res


def final_list(name, t, pick, note, rule=None):
    """名单只数不固定的轮次：pick(调参段前 5 名分数) 返回选名单的函数；rule 是可选的买入规则。
    登记名单口径（BH = 命中 ÷ 名单只数）和买入口径，看一次验证段。"""
    from research.shortlab.lab import VAL

    sel = pick(seg(t, TUNE))
    res = dict(name=name, pool="L", label="bh", model="list", note=note, sec=0)
    for nm, s in (("tune", TUNE), ("val", VAL)):
        a = seg(t, s)
        g = a[sel(a) & a.bh.notna()]  # 结果记缺失的信号日不计
        b = g[g.buy] if rule is None else g[g.buy & rule(g)]
        yr = lambda x: x.date.str[:4]  # noqa: E731
        res[nm] = {
            "all_days": a.date.nunique(),
            "list": m(g),
            "bought": bought(b),
            "by_year_BH": {y: round(x.bh.mean(), 3) for y, x in g.groupby(yr(g))},
            "by_year_n": {y: len(x) for y, x in g.groupby(yr(g))},
            "by_year_BHb": {y: round(x.bh.mean(), 3) for y, x in b.groupby(yr(b))},
            "by_year_net": {y: round(x.net.mean(), 4) for y, x in b.groupby(yr(b))},
            "by_year_nb": {y: len(x) for y, x in b.groupby(yr(b))},
        }
    open(HERE / "registry.jsonl", "a").write(
        json.dumps(res, ensure_ascii=False, default=float) + "\n"
    )
    for nm in ("tune", "val"):
        for k, v in res[nm].items():
            print("  ", nm, k, v, flush=True)
    return res


def thr_pick(q, k):
    """调参段每天前 5 名分数的 q 分位做门槛，每天最多 k 只。"""

    def pick(tu):
        thr = tu[tu.rk <= 5].p.quantile(q)
        return lambda a: (a.rk <= k) & (a.p >= thr)

    return pick


def exits(r):
    """三种卖法的毛收益（次日开盘买入起算），只用 dev.parquet 里已有的行；
    卖出日超出数据末尾、或持有期间停牌 / 被剔出面板的记缺失。
    a = 第三天收盘卖（同 x2）；
    b = 买入当天没涨停，次日开盘卖；涨停就拿着，到第一个不涨停日的次日开盘卖，最多看 5 天，
        第 5 天还涨停就第 6 天开盘卖；
    c = 买入后某天收盘跌破买入日最低价，次日开盘卖；否则第 5 天收盘卖。
    开盘卖出遇到跌停价开盘的顺延到下一个交易日开盘（最多顺延 3 天，仍跌停就按那天开盘价算）。
    返回 date, code, xa, xb, xc, hb, hc（h = 持有的交易日数，买入日算第 1 天）。"""
    r = r.sort_values(["code", "date"]).reset_index(drop=True)
    code = r.code.to_numpy()
    lr = np.log1p(r.ret.to_numpy(float))
    cs = np.cumsum(lr)
    first = np.r_[True, code[1:] != code[:-1]]
    base = np.maximum.accumulate(np.where(first, cs - lr, -np.inf))
    C = np.exp(cs - base)  # 复权收盘（每只股票自己的起点 = 1）
    pre = C / (1 + r.ret.to_numpy(float))
    Op, L = pre * (1 + r.openret.to_numpy(float)), pre * (1 + r.lowret.to_numpy(float))
    lim = r.lim.to_numpy(bool)
    dn_open = r.openret.to_numpy(float) <= -(r.pct.to_numpy(float) - 0.003)
    n = len(r)
    di = r.date.map({d: i for i, d in enumerate(sorted(r.date.unique()))}).to_numpy()

    def at(a, k):  # 同一只股票往后第 k 个交易日；中间停牌或被剔出面板（如戴帽）的记缺失
        out = np.full(n, np.nan)
        ok = (code[k:] == code[:-k]) & (di[k:] - di[:-k] == k)
        out[: n - k] = np.where(ok, a[k:].astype(float), np.nan)
        return out

    buy = at(Op, 1)
    Ok, Ck = {k: at(Op, k) for k in range(2, 10)}, {k: at(C, k) for k in range(1, 6)}
    limk = {k: at(lim, k) for k in range(1, 6)}
    dnk = {k: at(dn_open, k) for k in range(2, 10)}

    def sell_open(k):  # 第 k 行开盘卖，跌停开盘顺延
        px, done, day = np.full(n, np.nan), np.zeros(n, bool), np.full(n, np.nan)
        for j in range(k, k + 4):
            ok = ~done & ((dnk[j] == 0) | (j == k + 3))
            px, day = np.where(ok, Ok[j], px), np.where(ok, j, day)
            done |= ok | np.isnan(dnk[j])
        return px, day

    so = {k: sell_open(k) for k in range(2, 7)}
    xb, hb, open_ = np.full(n, np.nan), np.full(n, np.nan), np.ones(n, bool)
    for k in range(1, 6):  # 第 k 行（买入日 = 1）不涨停，或者已经是第 5 天
        hit = open_ & ((limk[k] == 0) | (k == 5))
        xb, hb = np.where(hit, so[k + 1][0] / buy - 1, xb), np.where(hit, so[k + 1][1] - 1, hb)
        open_ &= ~hit & ~np.isnan(limk[k])
    low1 = at(L, 1)
    xc, hc, open_ = np.full(n, np.nan), np.full(n, np.nan), np.ones(n, bool)
    for k in range(1, 5):
        hit = open_ & (Ck[k] < low1 * (1 - 1e-9))
        xc, hc = np.where(hit, so[k + 1][0] / buy - 1, xc), np.where(hit, so[k + 1][1] - 1, hc)
        open_ &= ~hit & ~np.isnan(Ck[k])
    xc, hc = np.where(open_, Ck[5] / buy - 1, xc), np.where(open_ & ~np.isnan(Ck[5]), 5, hc)
    hb, hc = np.where(np.isnan(xb), np.nan, hb), np.where(np.isnan(xc), np.nan, hc)
    return pd.DataFrame(
        dict(date=r.date, code=r.code, xa=Ck[2] / buy - 1, xb=xb, xc=xc, hb=hb, hc=hc)
    )


def final_exit(name, t, pick, col, note, rule=None):
    """只改卖点的轮次：名单和买入规则不变，同一批买入各按 a 和 col 两种卖法算收益。
    只算两种卖法都有卖出价的买入，看一次验证段。"""
    from research.shortlab.lab import VAL

    sel = pick(seg(t, TUNE))
    res = dict(name=name, pool="L", label="bh", model="exit", note=note, sec=0)
    h = "h" + col[1]

    def st(b, c):
        x = b[c] - COST
        return {
            "net": round(x.mean(), 4),
            "win": round((x > 0).mean(), 3),
            "med": round(x.median(), 4),
        }

    for nm, s in (("tune", TUNE), ("val", VAL)):
        a = seg(t, s)
        g = a[sel(a) & a.bh.notna()]  # 结果记缺失的信号日不计
        b = g[g.buy] if rule is None else g[g.buy & rule(g)]
        dropped = int((b.xa.isna() | b[col].isna()).sum())
        b = b[b.xa.notna() & b[col].notna()]
        yr = b.date.str[:4]
        res[nm] = {
            "all_days": a.date.nunique(),
            "listed": len(g),
            "list_days": g.date.nunique(),
            "BH": round(g.bh.mean(), 4),
            "n": len(b),
            "days": b.date.nunique(),
            "no_exit_price": dropped,
            "BHb": round(b.bh.mean(), 4),
            "a": st(b, "xa"),
            "new": {**st(b, col), "hold": round(b[h].mean(), 2)},
            "by_year_a": {y: st(x, "xa")["net"] for y, x in b.groupby(yr)},
            "by_year_new": {y: st(x, col)["net"] for y, x in b.groupby(yr)},
            "by_year_win_a": {y: st(x, "xa")["win"] for y, x in b.groupby(yr)},
            "by_year_win_new": {y: st(x, col)["win"] for y, x in b.groupby(yr)},
            "by_year_n": {y: len(x) for y, x in b.groupby(yr)},
        }
    open(HERE / "registry.jsonl", "a").write(
        json.dumps(res, ensure_ascii=False, default=float) + "\n"
    )
    for nm in ("tune", "val"):
        for k, v in res[nm].items():
            print("  ", nm, k, v, flush=True)
    return res
