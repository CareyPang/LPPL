"""涨停候选 v2：在 short_term_types 的逐日特征上加市场冷热、行业强度和个股涨停史，用梯度提升树打分。

登记与检验见 reports/limit_v2/report.md：开发段 2017–2024 定版，2025–2026 只验一次。
这里的特征函数同时供训练和每日任务使用；每日任务只有约 50 个交易日的特征行，
个股的 60 日 / 250 日涨停次数和“涨停后次日再涨停”的历史比例靠一份逐日滚动的状态表补足。
模型导出为纯数值的树结构，打分不依赖 scikit-learn 版本。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.eval import short_term_types as types

VERSION = "limit_v2"
LBH_VERSION = "limit_lbh_r7_v1"
LBH_THRESHOLD = 0.265
LBH_TOP_N = 3
LBH_OPEN_WINDOW = (0.02, 0.06)
TOP_N = types.TOP_N
SPAN = 250
STATE_COLS = ["code", "pair", "pl", "ages"]
GBM = {
    "max_iter": 200,
    "learning_rate": 0.06,
    "max_leaf_nodes": 15,
    "min_samples_leaf": 200,
    "l2_regularization": 1.0,
    "random_state": 0,
}
FIRST_SAMPLE = 1_000_000
MISS = ("触板未封住", "高开 3% 以上回落", "低开 3% 以上", "平开走弱")


def pool_rows(rows: pd.DataFrame) -> pd.DataFrame:
    """打分和统计只用涨跌幅限制 10% 的股票。"""
    return rows[rows.pct < 0.15].sort_values(["code", "date"]).reset_index(drop=True)


def market_features(r: pd.DataFrame) -> pd.DataFrame:
    """当天全市场的涨停只数变化、炸板率、昨日涨停股今天的平均涨幅；只用当天及以前。"""
    g = r.groupby("date")
    d = pd.DataFrame({"nl": g.lim.sum(), "nt": g.touch.sum()}).sort_index()
    d["yzt"] = r[r.pstreak >= 1].groupby("date").ret.mean()
    d["zb"] = 1 - d.nl / d.nt.clip(lower=1)
    d["nl_chg"] = np.log1p(d.nl) - np.log1p(d.nl.shift(1))
    d["nl5"] = np.log1p(d.nl) - np.log1p(d.nl.rolling(5).mean().shift(1))
    d["yzt3"] = d.yzt.rolling(3).mean()
    return d[["zb", "yzt", "yzt3", "nl_chg", "nl5"]]


def industry_features(r: pd.DataFrame) -> pd.DataFrame:
    g = r.groupby(["date", "l2"])
    ind = pd.DataFrame(
        {
            "ind_ret": g.ret.mean(),
            "ind_n": g.ret.size(),
            "ind_touch": g.touch.sum(),
            "_lim": g.lim.sum(),
        }
    ).reset_index()
    ind = ind.sort_values(["l2", "date"])
    by = ind.groupby("l2")
    ind["ind_lim_p"] = by._lim.shift(1)
    ind["ind_ret3"] = by.ind_ret.transform(lambda s: s.rolling(3, min_periods=1).sum())
    return ind.drop(columns="_lim")


def full_history(r: pd.DataFrame) -> pd.DataFrame:
    """有完整历史时的个股涨停史三列；r 已按 code、date 排序。"""
    g = r.groupby("code", sort=False)
    lim = r.lim.astype(float)
    prev = g.lim.shift(1).fillna(False).astype(bool)
    pair = (prev & r.lim).astype(float).groupby(r.code, sort=False).cumsum()
    pl = prev.astype(float).groupby(r.code, sort=False).cumsum()
    return pd.DataFrame(
        {
            "lim60": lim.groupby(r.code, sort=False).transform(
                lambda s: s.rolling(60, min_periods=1).sum()
            ),
            "lim250": lim.groupby(r.code, sort=False).transform(
                lambda s: s.rolling(SPAN, min_periods=1).sum()
            ),
            "cont_rate": (pair + 1) / (pl + 4),
        },
        index=r.index,
    )


def make_state(r: pd.DataFrame, asof: str) -> dict:
    """截至 asof 每只股票的累计数和最近 250 个有效交易日里各次涨停距今的行数。"""
    r = r[r.date <= asof]
    g = r.groupby("code", sort=False)
    prev = g.lim.shift(1).fillna(False).astype(bool)
    back = g.cumcount(ascending=False)
    recent = r[r.lim & (back < SPAN)]
    ages = back[recent.index].groupby(recent.code).agg(lambda s: sorted(int(v) for v in s))
    table = pd.DataFrame(
        {
            "pair": (prev & r.lim).groupby(r.code).sum().astype(int),
            "pl": prev.groupby(r.code).sum().astype(int),
        }
    )
    table["ages"] = ages.reindex(table.index).map(lambda v: v if isinstance(v, list) else [])
    return {"asof": asof, "codes": {c: (int(t.pair), int(t.pl), t.ages) for c, t in table.iterrows()}}


def roll_state(r: pd.DataFrame, state: dict, asof: str) -> tuple[pd.DataFrame, dict]:
    """把状态表滚到 asof，返回 asof 当天的三列和新状态。状态表必须不晚于 asof，且之后的行没有缺口。"""
    if state["asof"] > asof:
        raise ValueError(f"涨停史状态表截至 {state['asof']}，晚于 {asof}")
    if state["asof"] < asof and state["asof"] < r.date.min():
        raise ValueError(f"涨停史状态表截至 {state['asof']}，早于现有特征行的第一天 {r.date.min()}")
    codes = dict(state["codes"])
    new = r[(r.date > state["asof"]) & (r.date <= asof)]
    for code, lims in new.groupby("code", sort=False).lim:
        pair, pl, ages = codes.get(code, (0, 0, []))
        ages = list(ages)
        for lim in lims.to_numpy():
            prev = bool(ages) and ages[0] == 0
            ages = [a + 1 for a in ages if a + 1 < SPAN]
            pl += prev
            if lim:
                pair += prev
                ages.insert(0, 0)
        codes[code] = (int(pair), int(pl), ages)
    today = r.index[r.date == asof]
    rows = [codes.get(c, (0, 0, [])) for c in r.loc[today, "code"]]
    hist = pd.DataFrame(
        {
            "lim60": [float(sum(a < 60 for a in v[2])) for v in rows],
            "lim250": [float(len(v[2])) for v in rows],
            "cont_rate": [(v[0] + 1) / (v[1] + 4) for v in rows],
        },
        index=today,
    )
    return hist, {"asof": asof, "codes": codes}


def read_state(path: Path) -> dict | None:
    if not path.is_file():
        return None
    t = pd.read_csv(path, dtype=str, keep_default_na=False)
    asof = t.columns[-1]
    return {
        "asof": asof,
        "codes": {
            r.code: (int(r.pair), int(r.pl), [int(a) for a in r.ages.split()])
            for r in t.rename(columns={asof: "ages"}).itertuples()
        },
    }


def write_state(state: dict, path: Path) -> None:
    """最后一列的列名就是截止日，免得另存一个文件。"""
    rows = [
        (c, v[0], v[1], " ".join(str(a) for a in v[2]))
        for c, v in sorted(state["codes"].items())
        if v[1] or v[2]
    ]
    pd.DataFrame(rows, columns=[*STATE_COLS[:3], state["asof"]]).to_csv(path, index=False)


def extend(rows: pd.DataFrame, state: dict | None = None, asof: str | None = None):
    """在 types.day_features 的结果上加 v2 用到的列。

    state 为空时按完整历史计算（训练和回放）；否则只给 asof 当天补个股涨停史并返回滚动后的状态。
    """
    r = pool_rows(rows)
    g = r.groupby("code", sort=False)
    r["upshadow"] = (1 - r.pos) * r.amp
    r["amt5r"] = r.amt / g.amt.transform(lambda s: s.rolling(5, min_periods=1).mean().shift(1))
    r["ret1p"] = g.ret.shift(1).fillna(0)
    r["ret2p"] = g.ret.shift(2).fillna(0)
    r = r.join(market_features(r), on="date")
    r = r.merge(industry_features(r), on=["date", "l2"], how="left")
    r["ind_share"] = r.ind_lim / r.ind_n.clip(lower=1)
    r["ind_rank"] = r.groupby("date").ind_ret.rank(pct=True)
    if state is None:
        return r.join(full_history(r)), None
    hist, state = roll_state(r, state, asof)
    return r.join(hist), state


def X(d: pd.DataFrame, pool: str) -> pd.DataFrame:
    """pool 为 L（当天涨停）或 S（当天未涨停未跌停）。前半是 v0 的列，后半是 v2 新加的。"""
    if pool == "L":
        base = pd.DataFrame(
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
        )
    else:
        base = pd.DataFrame(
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
        )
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
    )
    return pd.concat([base, add.loc[:, ~add.columns.isin(base.columns)]], axis=1).astype(float)


def pool_of(r: pd.DataFrame, pool: str) -> pd.DataFrame:
    return r[r.lim] if pool == "L" else r[~r.lim & ~r.isdn]


def style(d: pd.DataFrame, pool: str) -> np.ndarray:
    """只按当天可见的量给候选分风格，用于展示和分组统计，不参与打分。"""
    if pool == "L":
        return np.select(
            [d.oneword & (d.streak >= 2), d.oneword, d.streak >= 3, d.streak == 2],
            ["一字连板", "一字首板", "换手3板以上", "换手2板"],
            "换手首板",
        )
    return np.select(
        [d.touch, d.pstreak >= 1, d.lastlim.between(1, 10), d.ind_lim >= 3, d.ret >= 0.05],
        ["炸板", "断板", "近10日涨停过", "板块跟风", "大涨未触板"],
        "其他",
    )


def miss(open_ret: float, touched: bool) -> str:
    """没涨停的候选次日是哪种情况；只在次日收盘后调用。"""
    if touched:
        return MISS[0]
    if open_ret >= 0.03:
        return MISS[1]
    if open_ret <= -0.03:
        return MISS[2]
    return MISS[3]


def export(model, x: pd.DataFrame, mu: pd.Series, sd: pd.Series) -> dict:
    """把 HistGradientBoostingClassifier 导出成数值表。"""
    trees = []
    for (p,) in model._predictors:
        n = p.nodes
        trees.append(
            {
                "f": n["feature_idx"].astype(int).tolist(),
                "t": [float(v) for v in n["num_threshold"]],
                "m": n["missing_go_to_left"].astype(int).tolist(),
                "l": n["left"].astype(int).tolist(),
                "r": n["right"].astype(int).tolist(),
                "leaf": n["is_leaf"].astype(int).tolist(),
                "v": [float(v) for v in n["value"]],
            }
        )
    return {
        "cols": list(x.columns),
        "mu": [float(v) for v in mu],
        "sd": [float(v) for v in sd],
        "base": float(np.ravel(model._baseline_prediction)[0]),
        "trees": trees,
    }


def _raw_score(model: dict, x: pd.DataFrame) -> np.ndarray:
    if list(x.columns) != model["cols"]:
        raise ValueError("特征列和模型不一致")
    z = (x.to_numpy(float) - np.array(model["mu"])) / np.array(model["sd"])
    raw = np.full(len(z), model["base"])
    rows = np.arange(len(z))
    for t in model["trees"]:
        f, thr, left, right = (np.array(t[k]) for k in ("f", "t", "l", "r"))
        leaf, value, miss_left = np.array(t["leaf"], bool), np.array(t["v"]), np.array(t["m"], bool)
        node = np.zeros(len(z), int)
        while not leaf[node].all():
            v = z[rows, f[node]]
            go = np.where(np.isnan(v), miss_left[node], v <= thr[node])
            node = np.where(leaf[node], node, np.where(go, left[node], right[node]))
        raw += value[node]
    return raw


def predict(model: dict, x: pd.DataFrame) -> np.ndarray:
    return 1 / (1 + np.exp(-_raw_score(model, x)))


def predict_reg(model: dict, x: pd.DataFrame) -> np.ndarray:
    """纯数值导出回归树（如单调约束效用树 HistGradientBoostingRegressor）的预测值。"""
    return _raw_score(model, x)


def utility_X(d: pd.DataFrame) -> pd.DataFrame:
    """构造单调约束效用回归树的 13 维无未来函数特征（要求 d 已含打分列 p 与 extend 特征）。"""
    n = len(d)
    idx = d.index

    def col(name: str, default: float) -> pd.Series:
        if name in d.columns:
            return pd.to_numeric(d[name], errors="coerce").fillna(default)
        return pd.Series(np.full(n, default, dtype=float), index=idx)

    return pd.DataFrame(
        {
            "p": col("p", 0.25),
            "streak": col("streak", 1.0),
            "lamt": np.log(col("amt", 3e8).clip(lower=1e6)),
            "lvr": np.log(col("vr", 1.0).clip(0.2, 10.0)),
            "amp": col("amp", 0.05).clip(0.0, 0.25),
            "upshadow": col("upshadow", 0.0).clip(0.0, 0.20),
            "lind": np.log1p(col("ind_lim", 1.0).clip(lower=0.0)),
            "ind_ret": col("ind_ret", 0.0),
            "zb": col("zb", 0.30),
            "yzt": col("yzt", 0.0),
            "yzt3": col("yzt3", 0.0),
            "lnl": np.log1p(col("nlim_d", 40.0).clip(lower=0.0)),
            "cont_rate": col("cont_rate", 0.25),
        },
        index=idx,
    ).astype(float)


def top(r: pd.DataFrame, model: dict, pool: str, n: int = TOP_N) -> pd.DataFrame:
    """每天分数最高的 n 只；同分取成交额大的。"""
    p = pool_of(r, pool)
    if p.empty:
        return p.assign(p=np.nan, style="")
    p = p.assign(p=predict(model, X(p, pool)), style=style(p, pool))
    return p.sort_values(["date", "p", "amt"], ascending=[True, False, False]).groupby("date").head(n)


def top_r7(
    r: pd.DataFrame,
    model: dict,
    threshold: float = LBH_THRESHOLD,
    n: int = LBH_TOP_N,
) -> pd.DataFrame:
    """L-R7 精选连板：用 L_bh（买得到且涨停）模型打分，只保留 >= threshold 且每天最多 n 只（允许空仓）。"""
    p = pool_of(r, "L")
    if p.empty:
        return p.assign(p=np.nan, style="")
    p = p.assign(p=predict(model, X(p, "L")), style=style(p, "L"))
    p = p.sort_values(["date", "p", "amt"], ascending=[True, False, False]).groupby("date").head(n)
    return p[p["p"] >= threshold]


def fit(r: pd.DataFrame, pool: str, start: str) -> dict:
    """只用结果日早于 start 的信号拟合；start 是模型开始使用的第一个信号日。"""
    from sklearn.ensemble import HistGradientBoostingClassifier

    days = np.array(sorted(r.date.unique()))
    label_date = r.date.map(dict(zip(days[:-1], days[1:], strict=True)))
    p = pool_of(r, pool)
    tr = p[(label_date[p.index] < start) & p.nlim.notna()]
    if not len(tr) or tr.date.max() >= start:
        raise ValueError("训练样本不能晚于模型启用日")
    if pool == "S" and len(tr) > FIRST_SAMPLE:
        tr = tr.sample(FIRST_SAMPLE, random_state=0)
    x = X(tr, pool)
    mu, sd = x.mean(), x.std().replace(0, 1)
    m = HistGradientBoostingClassifier(**GBM).fit((x - mu) / sd, tr.nlim.astype(int))
    out = export(m, x, mu, sd)
    check = x.iloc[:5000]
    if not np.allclose(predict(out, check), m.predict_proba((check - mu) / sd)[:, 1], atol=1e-9):
        raise RuntimeError("导出的树和原模型打分不一致")
    out.update(train_n=int(len(tr)), train_to=str(tr.date.max()), start=start)
    return out


def walk(r: pd.DataFrame, pool: str, years: range) -> tuple[pd.DataFrame, dict]:
    """逐年回放：每年第一个交易日前重拟合一次，只用结果日更早的信号；返回各年前 n 只和最后一年的模型。"""
    out, model = [], {}
    last = r.date.max()
    for year in years:
        te = r[r.date.str[:4] == str(year)]
        if pool_of(te, pool).empty:
            continue
        model = fit(r, pool, pool_of(te, pool).date.min())
        out.append(top(te[te.date < last], model, pool))
    return pd.concat(out), model


def summary(t: pd.DataFrame, r: pd.DataFrame, pool: str) -> dict:
    base = pool_of(r[r.date.isin(set(t.date))], pool)
    lost = t[t.nlim == 0]
    why = pd.Series([miss(g, bool(x)) for g, x in zip(lost.gap, lost.ntouch, strict=True)])
    return {
        **types._pick_stats(t, base),
        "range": [str(t.date.min()), str(t.date.max())],
        "years": {y: round(float(g.nlim.mean()), 4) for y, g in t.groupby(t.date.str[:4])},
        "styles": {
            k: {"picks": int(len(g)), "hit": round(float(g.nlim.mean()), 4)}
            for k, g in sorted(t.groupby("style"), key=lambda kv: -len(kv[1]))
        },
        "miss": {k: round(float((why == k).mean()), 4) for k in MISS},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stocks", type=Path, required=True, help="baostock 逐股日线目录")
    parser.add_argument("--calendar", type=Path, required=True)
    parser.add_argument("--industry", type=Path, default=Path("data/market/sw_industry_history.csv"))
    parser.add_argument("--dev", nargs=2, type=int, default=(2017, 2024), help="开发段起止年")
    parser.add_argument("--hold", nargs=2, type=int, default=(2025, 2026), help="留存段起止年")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--out", type=Path, default=Path("reports/limit_v2"))
    args = parser.parse_args()
    rows = types.load(args.stocks, args.calendar, args.industry, args.workers)
    r, _ = extend(rows[rows.date >= types.START])
    model: dict = {"version": VERSION, "gbm": GBM}
    result: dict = {"version": VERSION, "top_n": TOP_N, "cost": types.COST}
    for pool in "LS":
        dev, _ = walk(r, pool, range(args.dev[0], args.dev[1] + 1))
        hold, model[pool] = walk(r, pool, range(args.hold[0], args.hold[1] + 1))
        result[pool] = {
            "dev": summary(dev, r, pool),
            "test": summary(hold, r, pool),
            "train_to": model[pool]["train_to"],
            "start": model[pool]["start"],
        }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "model.json").write_text(json.dumps(model, separators=(",", ":")), encoding="utf-8")
    (args.out / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    write_state(make_state(r, r.date.max()), args.out / "state_seed.csv")
    print({k: (result[k]["dev"]["hit"], result[k]["test"]["hit"]) for k in "LS"})


if __name__ == "__main__":
    main()
