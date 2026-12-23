"""短线类型探索 short_term_types_v1：31 种日线类型的次日买入结果，以及“次日涨停”打分模型。

类型没有预先登记，属于探索，不能当作通过检验的买点；见 reports/short_term_types/report.md。
`stock_features` 和 `day_features` 同时供每日复盘使用：给足够长的近期日线，取最后一个交易日。
"""

from __future__ import annotations

import argparse
import json
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

from research.eval.short_term_sentiment import COLS, attach_industry, limit_pct, limit_prices

VERSION = "short_term_types_v1"
START = "2014-11-03"
SEGMENTS = (("2014", "2018"), ("2019", "2021"), ("2022", "2099"))
DEV_END = "2021-12-31"
COST = 0.003
HOLDS = (2, 3, 5, 10)
MAIN_HOLD = 3
EPS = 1e-9
MIN_DAYS = 120
GAPS = {
    "全部": (-9.0, 9.0),
    "次日高开 2%–6%": (0.02, 0.06),
    "次日平开 ±2%": (-0.02, 0.02),
    "次日低开超 2%": (-9.0, -0.02),
    "次日高开超 6%": (0.06, 9.0),
}
MODEL_COLS = [
    "s2", "s3", "s4", "oneword", "lind", "s2lind", "shrink", "lvr",
    "top", "openret", "lowret", "lnl", "cnt10", "r20",
]  # fmt: skip


FIRST_COLS = [
    "touch", "ret", "ret7", "ret5", "pos", "lvr", "amp", "pst", "pst2", "cnt10", "lim20", "t10",
    "ll5", "ll10", "lind", "lnl", "r5", "r20", "d5", "d20", "nh", "lamt", "lpx", "touch_ind",
]  # fmt: skip
TOP_N = 5


def _shift(a: np.ndarray, k: int, fill) -> np.ndarray:
    """k>0 取后 k 行，k<0 取前 |k| 行。"""
    out = np.full(len(a), fill, dtype=bool if a.dtype == bool else float)
    if k > 0 and k < len(a):
        out[:-k] = a[k:]
    elif k < 0 and -k < len(a):
        out[-k:] = a[:k]
    return out


def stock_features(
    frame: pd.DataFrame, order: dict[str, int], min_days: int = MIN_DAYS
) -> pd.DataFrame:
    """一只股票的逐日特征和之后的结果；frame 为按日期排序的未复权日线（列同 COLS）。"""
    f = frame[(frame.tradestatus == 1) & (frame.volume > 0) & (frame.preclose > 0)]
    f = f[f.date.isin(order)].reset_index(drop=True)
    n = len(f)
    if n <= min_days:
        return pd.DataFrame()
    code, dates = f.code.iloc[0], f.date.to_numpy()
    cal = np.array([order[d] for d in dates])
    c, o, h, lo, pre = (f[k].to_numpy(float) for k in ("close", "open", "high", "low", "preclose"))
    amt = f.amount.to_numpy(float)
    adj = np.cumprod(c / pre)
    scale = adj / c
    pct = np.array([limit_pct(code, d) for d in dates])
    lims = [limit_prices(p, q) for p, q in zip(pre, pct, strict=True)]
    up, down = np.array([x[0] for x in lims]), np.array([x[1] for x in lims])
    lim, touch, oneword = c >= up - EPS, h >= up - EPS, lo >= up - EPS
    isdn = c <= down + EPS
    streak, lastlim = np.zeros(n, int), np.full(n, 999)
    gap = 999
    for i in range(n):
        joined = i > 0 and cal[i] - cal[i - 1] == 1
        streak[i] = (streak[i - 1] + 1 if joined else 1) if lim[i] else 0
        gap = 0 if lim[i] else gap + 1
        lastlim[i] = gap
    s = pd.Series
    ma5, ma10, ma20, ma60 = (s(adj).rolling(k).mean().to_numpy() for k in (5, 10, 20, 60))
    amt20 = s(amt).rolling(20).mean().to_numpy()
    ha, la, oa = h * scale, lo * scale, o * scale
    nxt = _shift(cal.astype(float), 1, 1e12) - cal == 1
    buy = _shift(oa, 1, np.nan)
    out = {
        "date": dates,
        "code": code,
        "elig": (f.isST.to_numpy() == 0) & (np.arange(n) >= min_days),
        "nxt": nxt,
        "open_lim": _shift(o >= up - EPS, 1, True),
        "gap": buy / adj - 1,
        "pct": pct,
        "ret": c / pre - 1,
        "lim": lim,
        "touch": touch,
        "oneword": oneword,
        "isdn": isdn,
        "streak": streak,
        "pstreak": _shift(streak.astype(float), -1, 0.0).astype(int),
        "lastlim": lastlim,
        "limcnt10": s(lim.astype(float)).rolling(10).sum().to_numpy(),
        "amt": amt,
        "amt20": amt20,
        "vr": amt / _shift(amt20, -1, np.nan),
        "d5": adj / ma5 - 1,
        "d10": adj / ma10 - 1,
        "d20": adj / ma20 - 1,
        "d60": adj / ma60 - 1,
        "l10": la / ma10 - 1,
        "l20": la / ma20 - 1,
        "r20": adj / _shift(adj, -20, np.nan) - 1,
        "r20p": _shift(adj, -1, np.nan) / _shift(adj, -21, np.nan) - 1,
        "r5p": _shift(adj, -1, np.nan) / _shift(adj, -6, np.nan) - 1,
        "dd20": adj / s(ha).rolling(20).max().to_numpy() - 1,
        "nh120": adj > _shift(s(ha).rolling(120).max().to_numpy(), -1, np.nan),
        "amp": (h - lo) / pre,
        "pos": np.where(h > lo, (c - lo) / np.where(h > lo, h - lo, 1.0), 0.5),
        "r5": adj / _shift(adj, -5, np.nan) - 1,
        "lim20": s(lim.astype(float)).rolling(20).sum().to_numpy(),
        "touch10": s(touch.astype(float)).rolling(10).sum().to_numpy(),
        "lowret": lo / pre - 1,
        "openret": o / pre - 1,
        "close": c,
        "nlim": np.where(nxt, _shift(lim, 1, False), np.nan),
        "ntouch": np.where(nxt, _shift(touch, 1, False), np.nan),
    }
    for k in HOLDS:
        ok = _shift(cal.astype(float), k, 1e12) - cal <= k + 10
        out[f"x{k}"] = np.where(ok, _shift(adj, k, np.nan) / buy - 1, np.nan)
    rows = pd.DataFrame(out)
    return rows[rows.elig].drop(columns="elig")


def day_features(rows: pd.DataFrame) -> pd.DataFrame:
    """加上当日全市场和同行业的量：涨停只数、最高板、同行业涨停只数、全市场等权 20 日涨幅。"""
    g = rows.groupby("date")
    day = pd.DataFrame(
        {"nlim_d": g.lim.sum(), "maxh": g.streak.max(), "mret": g.ret.mean()}
    ).sort_index()
    eq = (1 + day.mret).cumprod()
    day["m20"] = eq.pct_change(20)
    buyable = rows[rows.nxt & ~rows.open_lim].groupby("date")
    for k in HOLDS:
        if f"x{k}" in rows:
            day[f"m{k}"] = buyable[f"x{k}"].mean()  # 基准和各类型一样只算次日买得到的
    out = rows.join(day.drop(columns="mret"), on="date")
    sealed = (
        out[out.lim]
        .groupby(["date", "l2"])
        .agg(ind_lim=("lim", "sum"), ind_maxs=("streak", "max"), ind_maxamt=("amt", "max"))
    )
    out = out.join(sealed, on=["date", "l2"])
    out["ind_lim"] = out.ind_lim.fillna(0)
    out["amt_rank"] = out.groupby("date").amt.rank(ascending=False)
    return out


def type_masks(r: pd.DataFrame) -> dict[str, pd.Series]:
    fb = r.lim & (r.streak == 1) & ~r.oneword
    return {
        "首板（非一字）": fb,
        "首板，同行业涨停 3 只以上": fb & (r.ind_lim >= 3),
        "首板，同行业涨停 5 只以上": fb & (r.ind_lim >= 5),
        "首板，同行业涨停股里成交额最大": fb & (r.ind_lim >= 3) & (r.amt >= r.ind_maxamt),
        "首板，创 120 日新高": fb & r.nh120,
        "首板，20 日涨幅不到 10%": fb & (r.r20 < 0.10),
        "首板，涨停前 20 日跌超 15%": fb & (r.r20p < -0.15),
        "首板，成交额超过 20 日均额 2 倍": fb & (r.vr >= 2),
        "首板，成交额不到 20 日均额 1.2 倍": fb & (r.vr < 1.2),
        "首板，成交额 10 亿元以上": fb & (r.amt >= 1e9),
        "首板，涨跌幅限制 20%": fb & (r.pct > 0.15),
        "2 板": r.lim & (r.streak == 2) & ~r.oneword,
        "3 板": r.lim & (r.streak == 3) & ~r.oneword,
        "4 板及以上": r.lim & (r.streak >= 4) & ~r.oneword,
        "行业高度龙（2 板以上且行业内最高）": r.lim & (r.streak >= 2) & (r.ind_lim >= 3)
        & (r.streak >= r.ind_maxs) & ~r.oneword,
        "全市场最高板（3 板以上）": r.lim & (r.streak >= 3) & (r.streak >= r.maxh) & ~r.oneword,
        "断板（此前 2 板以上，今天没封住）": (r.pstreak >= 2) & ~r.lim & ~r.isdn,
        "断板收红": (r.pstreak >= 2) & ~r.lim & (r.ret > 0),
        "断板跌超 5%": (r.pstreak >= 2) & ~r.lim & (r.ret < -0.05) & ~r.isdn,
        "炸板（触板没封住，昨天没涨停）": r.touch & ~r.lim & (r.pstreak == 0),
        "首板次日下跌": (r.pstreak == 1) & ~r.lim & (r.ret < 0) & ~r.isdn,
        "涨停后 2–5 日缩量回踩 5 日线": type_pullback5(r),
        "涨停后 3–10 日回踩 10 日线不破": (r.lastlim >= 3) & (r.lastlim <= 10) & (r.l10 <= 0.005)
        & (r.d10 >= -0.01) & (r.r20 > 0.15),
        "容量股回踩 10 日线（20 日均额 10 亿元以上，20 日涨 20% 以上）": (r.amt20 >= 1e9)
        & (r.r20 >= 0.20) & (r.l10 <= 0) & (r.d10 >= -0.03),
        "容量股回踩 20 日线（20 日均额 10 亿元以上，在 60 日线上）": (r.amt20 >= 1e9)
        & (r.l20 <= 0) & (r.d20 >= -0.02) & (r.d60 > 0.05) & (r.dd20 < -0.10),
        "强势股首阴（5 日涨 20% 以上，昨天涨停，今天跌超 3%）": (r.r5p >= 0.20)
        & (r.ret < -0.03) & (r.pstreak >= 1) & ~r.isdn,
        "放量突破 120 日新高（涨 3%–8%，没涨停）": r.nh120 & r.ret.between(0.03, 0.08)
        & (r.vr >= 1.5) & (r.amt20 >= 3e8) & ~r.lim,
        "成交额全市场前 20 且涨超 3%": (r.amt_rank <= 20) & (r.ret > 0.03) & ~r.lim,
        "成交额全市场前 20 且跌超 3%": (r.amt_rank <= 20) & (r.ret < -0.03),
        "跌停（非一字）": r.isdn & (r.amp > 0.01),
        "20 日跌超 30% 后放量长阳": type_rebound(r),
    }  # fmt: skip


def type_pullback5(r: pd.DataFrame) -> pd.Series:
    return (r.lastlim >= 2) & (r.lastlim <= 5) & r.d5.between(-0.03, 0.01) & (r.vr < 0.8)


def type_rebound(r: pd.DataFrame) -> pd.Series:
    return (r.r20p < -0.30) & (r.ret > 0.05) & ~r.lim


def _stat(x: pd.DataFrame, hold: int, min_n: int = 150) -> dict | None:
    v = x[f"x{hold}"].dropna()
    if len(v) < min_n:
        return None
    xs = x.loc[v.index]
    net = v - COST
    daily = net.groupby(xs.date).mean()
    excess = (v - xs[f"m{hold}"]).groupby(xs.date).mean()
    year = daily.index.str[:4]
    win, loss = net[net > 0], net[net <= 0]
    seg = [
        round(float(daily[(year >= a) & (year <= b)].mean()), 5)
        if ((year >= a) & (year <= b)).sum() >= 20
        else None
        for a, b in SEGMENTS
    ]
    return {
        "n": int(len(v)),
        "days": int(len(daily)),
        "win": round(float((net > 0).mean()), 4),
        "mean": round(float(net.mean()), 5),
        "daymean": round(float(daily.mean()), 5),
        "daywin": round(float((daily > 0).mean()), 4),
        "t": round(float(daily.mean() / daily.std() * np.sqrt(len(daily))), 2),
        "excess": round(float(excess.mean()), 5),
        "wl": round(float(win.mean() / -loss.mean()), 3),
        "p5": round(float(net.quantile(0.05)), 4),
        "seg": seg,
    }


def _model_x(d: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "s2": d.streak == 2,
            "s3": d.streak == 3,
            "s4": d.streak >= 4,
            "oneword": d.oneword,
            "lind": np.log1p(d.ind_lim),
            "s2lind": (d.streak == 2) * np.log1p(d.ind_lim),
            "shrink": d.vr < 0.8,
            "lvr": np.log(d.vr.clip(0.2, 10)).fillna(0),
            "top": d.streak >= d.maxh,
            "openret": d.openret.clip(-0.1, 0.1),
            "lowret": d.lowret.clip(-0.1, 0.1),
            "lnl": np.log1p(d.nlim_d),
            "cnt10": d.limcnt10.fillna(0),
            "r20": d.r20.clip(-0.5, 2).fillna(0),
        }
    ).astype(float)[MODEL_COLS]


def _first_x(d: pd.DataFrame) -> pd.DataFrame:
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
    ).astype(float)[FIRST_COLS]


def first_pool(r: pd.DataFrame) -> pd.DataFrame:
    """首板候选的打分对象：当天没有涨停也没有跌停、涨跌幅限制 10% 的股票。"""
    return r[~r.lim & ~r.isdn & (r.pct < 0.15)]


def limit_pool(r: pd.DataFrame, allow_oneword: bool) -> pd.DataFrame:
    """打分对象：当天收盘涨停、涨跌幅限制 10% 的股票。"""
    pool = r[r.lim & (r.pct < 0.15)]
    return pool if allow_oneword else pool[~pool.oneword]


def score(pool: pd.DataFrame, model: dict, first: bool = False) -> np.ndarray:
    x = _first_x(pool) if first else _model_x(pool)
    z = x.to_numpy() @ np.array(model["coef"]) + model["intercept"]
    return 1 / (1 + np.exp(-z))


def top_pick(pool: pd.DataFrame, model: dict, n: int = 1, first: bool = False) -> pd.DataFrame:
    """每天分数最高的 n 只；同分取成交额大的。"""
    ranked = pool.assign(p=score(pool, model, first)).sort_values(
        ["date", "p", "amt"], ascending=[True, False, False]
    )
    return ranked.groupby("date").head(n)


def _pick_stats(top: pd.DataFrame, pool: pd.DataFrame) -> dict:
    buy = top[top.nxt & ~top.open_lim]
    net = (buy.x2 - COST).dropna()
    return {
        "days": int(top.date.nunique()),
        "picks": int(len(top)),
        "day_any": round(float(top.groupby("date").nlim.max().mean()), 4),
        "hit": round(float(top.nlim.mean()), 4),
        "touch": round(float(top.ntouch.mean()), 4),
        "base": round(float(pool.nlim.mean()), 4),
        "buyable": round(float(len(buy) / len(top)), 4),
        "hit_buyable": round(float(buy.nlim.mean()), 4),
        "net_mean": round(float(net.mean()), 5),
        "net_median": round(float(net.median()), 5),
        "net_win": round(float((net > 0).mean()), 4),
    }


def fit_models(r: pd.DataFrame) -> dict:
    """开发段（到 2021 年底）拟合，2022 年以后只用来检验。"""
    out = {}
    for key, allow in (("all", True), ("open", False)):
        # 次日停牌的股票事前不知道，排名时留在池里；拟合只能用有结果的
        pool = limit_pool(r[r.date < r.date.max()], allow)
        dev, test = pool[pool.date <= DEV_END], pool[pool.date > DEV_END]
        known = dev[dev.nlim.notna()]
        fit = LogisticRegression(C=1.0, max_iter=3000).fit(_model_x(known), known.nlim.astype(int))
        model = {
            "coef": [round(float(x), 5) for x in fit.coef_[0]],
            "intercept": round(float(fit.intercept_[0]), 5),
        }
        picks = top_pick(test, model)
        out[key] = {
            **model,
            "dev": _pick_stats(top_pick(dev, model), dev),
            "test": _pick_stats(picks, test),
            "test_years": {
                y: _pick_stats(g, test[test.date.str[:4] == y])
                for y, g in picks.groupby(picks.date.str[:4])
            },
        }
        if allow:
            out[key]["top5"] = _split_stats(dev, test, model, False)
    out["first"] = fit_first(r)
    return out


def _split_stats(dev: pd.DataFrame, test: pd.DataFrame, model: dict, first: bool) -> dict:
    picks = top_pick(test, model, TOP_N, first)
    return {
        "dev": _pick_stats(top_pick(dev, model, TOP_N, first), dev),
        "test": _pick_stats(picks, test),
        "test_years": {
            y: _pick_stats(g, test[test.date.str[:4] == y])
            for y, g in picks.groupby(picks.date.str[:4])
        },
    }


def fit_first(r: pd.DataFrame) -> dict:
    """首板候选：当天没涨停的股票次日涨停的打分；同样开发段拟合、2022 年以后检验。"""
    pool = first_pool(r[r.date < r.date.max()])
    dev, test = pool[pool.date <= DEV_END], pool[pool.date > DEV_END]
    known = dev[dev.nlim.notna()]
    x = _first_x(known)
    mu, sd = x.mean(), x.std()
    fit = LogisticRegression(C=1.0, max_iter=3000).fit((x - mu) / sd, known.nlim.astype(int))
    coef = fit.coef_[0] / sd.to_numpy()
    model = {
        "coef": [round(float(v), 6) for v in coef],
        "intercept": round(float(fit.intercept_[0] - (coef * mu.to_numpy()).sum()), 6),
    }
    return {**model, "top5": _split_stats(dev, test, model, True)}


def summarise(r: pd.DataFrame) -> dict:
    r = r[r.date >= START]
    r = r.assign(buy=r.nxt & ~r.open_lim)
    masks = type_masks(r)
    types, combos = [], []
    for name, mask in masks.items():
        base = r[mask & r.buy]
        for gap, (lo, hi) in GAPS.items():
            x = base if gap == "全部" else base[base.gap.between(lo, hi)]
            for hold in HOLDS:
                st = _stat(x, hold)
                if st is None:
                    continue
                stable = st["t"] > 2 and all(v is not None and v > 0 for v in st["seg"])
                combos.append({"type": name, "gap": gap, "hold": hold, "stable": stable, **st})
                if gap == "全部" and hold == MAIN_HOLD:
                    types.append({"type": name, **st})
    weak = r.m20 < -0.10
    regime = []
    for name in (
        "首板（非一字）",
        "断板（此前 2 板以上，今天没封住）",
        "涨停后 2–5 日缩量回踩 5 日线",
        "20 日跌超 30% 后放量长阳",
    ):
        regime.append(
            {
                "type": name,
                "all": _stat(r[masks[name] & r.buy], MAIN_HOLD),
                "weak": _stat(r[masks[name] & r.buy & weak], MAIN_HOLD, 100),
            }
        )
    everything = r[r.buy]
    regime.append(
        {
            "type": "全部股票（基准）",
            "all": _stat(everything, MAIN_HOLD),
            "weak": _stat(everything[everything.m20 < -0.10], MAIN_HOLD, 100),
        }
    )
    return {
        "version": VERSION,
        "range": [str(r.date.min()), str(r.date.max())],
        "evidence_level": "exploratory",
        "cost": COST,
        "hold": MAIN_HOLD,
        "segments": ["2014–2018", "2019–2021", "2022 年以后"],
        "stock_days": int(len(r)),
        "sessions": int(r.date.nunique()),
        "types": types,
        "combos": {
            "tested": len(combos),
            "stable": [c for c in combos if c["stable"]],
        },
        "regime": {"rule": "全市场等权 20 日涨幅低于 −10%", "rows": regime},
        "limit_model": {"cols": MODEL_COLS, "dev_end": DEV_END, **fit_models(r)},
    }


def _one(args: tuple[Path, dict[str, int]]) -> pd.DataFrame | None:
    path, order = args
    try:
        frame = pd.read_csv(path, usecols=COLS, dtype={"date": str, "code": str})
    except (ValueError, pd.errors.EmptyDataError):
        return None
    rows = stock_features(frame.drop_duplicates("date").sort_values("date"), order)
    return rows if len(rows) else None


def load(stocks: Path, calendar: Path, industry: Path, workers: int) -> pd.DataFrame:
    days = sorted(pd.read_csv(calendar, dtype=str).date)
    order = {d: i for i, d in enumerate(days)}
    jobs = [(p, order) for p in sorted(stocks.glob("*.csv"))]
    with Pool(workers) as pool:
        parts = [x for x in pool.imap_unordered(_one, jobs, chunksize=40) if x is not None]
    rows = attach_industry(pd.concat(parts, ignore_index=True), pd.read_csv(industry, dtype=str))
    return day_features(rows)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stocks", type=Path, required=True, help="baostock 逐股日线目录")
    parser.add_argument("--calendar", type=Path, required=True, help="交易日历 csv，列 date")
    parser.add_argument(
        "--industry", type=Path, default=Path("data/market/sw_industry_history.csv")
    )
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = summarise(load(args.stocks, args.calendar, args.industry, args.workers))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    m = result["limit_model"]
    print(
        len(result["types"]), len(result["combos"]["stable"]), m["all"]["test"], m["open"]["test"]
    )


if __name__ == "__main__":
    main()
