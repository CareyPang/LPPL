"""预登记检验 short_term_styles_v2：打板接力、回调低吸、断板博弈、反包确认四种买点。

登记见 docs/preregistration_short_term_styles_v2.md。只读 baostock 逐股日线目录（可给多个，按日期拼接）。
`stock_signals` 同时供每日留存使用：给足够长的近期日线，取最后一个交易日的信号。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.eval.short_term_sentiment import COLS, attach_industry, limit_pct, limit_prices

VERSION = "short_term_styles_v2"
START, END = "2014-11-03", "2026-11-27"
SEGMENTS = (
    ("2014-11-03", "2018-12-31"),
    ("2019-01-01", "2021-12-31"),
    ("2022-01-01", "2026-11-27"),
)
SEED, DRAWS = 20261220, 5000
TESTS = 4
LEVEL = 1 - 0.05 / TESTS
COST = 0.003
HORIZONS = (1, 3, 5, 10)
MIN_DAYS = 200
EPS = 1e-9

AMOUNT_MIN = 1e9
AMOUNT_RANK = 3
RUNUP_MIN = 0.30
PEAK_AGO = (2, 15)
LOOKBACK = 20
MA = 10

RULES = {
    "A": {"name": "打板接力", "ret": "a_ret", "bench": "cc1", "main": None},
    "B": {"name": "回调低吸", "ret": "r5", "bench": "r5", "main": 5},
    "C": {"name": "断板博弈", "ret": "r1", "bench": "r1", "main": 1},
    "D": {"name": "反包确认", "ret": "r1", "bench": "r1", "main": 1},
}


def _ahead(values: np.ndarray, k: int, fill) -> np.ndarray:
    out = np.full(len(values), fill, dtype=float if isinstance(fill, float) else values.dtype)
    if k < len(values):
        out[: len(values) - k] = values[k:]
    return out


def _back(values: np.ndarray, k: int, fill) -> np.ndarray:
    out = np.full(len(values), fill, dtype=values.dtype)
    if k < len(values):
        out[k:] = values[: len(values) - k]
    return out


def pullback_flags(
    high: np.ndarray, low: np.ndarray, ma: np.ndarray, is_limit: np.ndarray, where: np.ndarray
) -> np.ndarray:
    """规则 B 的形态部分（不含成交额条件）；只在 where 为真的行上判断。"""
    out = np.zeros(len(high), dtype=bool)
    for i in np.flatnonzero(where):
        if i < LOOKBACK - 1 or np.isnan(ma[i]) or low[i] > ma[i] + EPS:
            continue
        window = high[i - LOOKBACK + 1 : i + 1]
        p = i - LOOKBACK + 1 + int(len(window) - 1 - np.argmax(window[::-1]))
        if not PEAK_AGO[0] <= i - p <= PEAK_AGO[1] or p < LOOKBACK:
            continue
        base = low[p - LOOKBACK : p + 1].min()
        if high[p] / base - 1 < RUNUP_MIN or not is_limit[p - LOOKBACK : p + 1].any():
            continue
        if np.any(low[p + 1 : i] <= ma[p + 1 : i] + EPS):
            continue
        out[i] = True
    return out


def stock_signals(frame: pd.DataFrame, order: dict[str, int]) -> pd.DataFrame:
    """一只股票的逐日信号与之后的涨跌幅；frame 为该股按日期排序的原始日线，order 为全市场交易日序号。"""
    f = frame[(frame.tradestatus == 1) & (frame.volume > 0) & (frame.preclose > 0)].reset_index(
        drop=True
    )
    n = len(f)
    if n < 61:
        return pd.DataFrame()
    code = f.code.iloc[0]
    dates = f.date.to_numpy()
    cal = np.array([order[d] for d in dates])
    close, opn, pre = f.close.to_numpy(float), f.open.to_numpy(float), f.preclose.to_numpy(float)
    high, low = f.high.to_numpy(float), f.low.to_numpy(float)
    amount = f.amount.to_numpy(float)
    adj = np.cumprod(close / pre)
    scale = adj / close
    open_adj, high_adj, low_adj = opn * scale, high * scale, low * scale
    lims = [limit_prices(p, limit_pct(code, d)) for p, d in zip(pre, dates, strict=True)]
    up, down = np.array([x[0] for x in lims]), np.array([x[1] for x in lims])
    is_limit = close >= up - EPS
    touch = high >= up - EPS
    one_word = low >= up - EPS
    is_down = close <= down + EPS
    stuck = is_down & (high <= down + EPS)
    streak = np.zeros(n, dtype=int)
    for i in range(n):
        # 中间隔了停牌的不算连续：只有上一行正好是上一个交易日才接着数
        joined = i > 0 and cal[i] - cal[i - 1] == 1
        streak[i] = (streak[i - 1] + 1 if joined else 1) if is_limit[i] else 0
    eligible = (f.isST.to_numpy() == 0) & (np.arange(n) >= 60)

    def gap_back(k: int) -> np.ndarray:
        return cal - _back(cal, k, -(10**6)) == k

    ma = pd.Series(adj).rolling(MA).mean().to_numpy()
    amt20 = pd.Series(amount).rolling(LOOKBACK).mean().to_numpy()

    next_is_tomorrow = _ahead(cal, 1, 10**9) - cal == 1
    buy = _ahead(open_adj, 1, np.nan)
    buyable = next_is_tomorrow & ~_ahead(opn >= up - EPS, 1, True)

    prev_streak = _back(streak, 1, 0)
    sig_a = touch & ~one_word & (prev_streak >= 1) & gap_back(1)
    a_entry = up * scale
    a_ok = _ahead(cal, 1, 10**9) - cal <= 12
    a_ret = np.where(a_ok, _ahead(adj, 1, np.nan) / a_entry - 1, np.nan)

    shape_b = pullback_flags(high_adj, low_adj, ma, is_limit, amt20 >= AMOUNT_MIN)

    both_one_word = _back(one_word, 1, False) & _back(one_word, 2, False)
    sig_c = (prev_streak >= 2) & gap_back(1) & ~is_limit & ~is_down & ~both_one_word

    not_limit_1, down_1 = ~_back(is_limit, 1, True), _back(is_down, 1, True)
    one_day = (
        (_back(streak, 2, 0) >= 2)
        & gap_back(2)
        & ~down_1
        & (adj >= _back(adj, 2, np.inf) * (1 - 1e-9))
    )
    two_day = (
        ~_back(is_limit, 2, True)
        & (_back(streak, 3, 0) >= 2)
        & gap_back(3)
        & ~down_1
        & ~_back(is_down, 2, True)
        & (adj >= _back(adj, 3, np.inf) * (1 - 1e-9))
    )
    sig_d = is_limit & not_limit_1 & (one_day | two_day)

    out = {
        "date": dates,
        "code": code,
        "eligible": eligible,
        "buyable": buyable,
        "limit": is_limit,
        "streak": streak,
        "prev_streak": prev_streak,
        "ret": (close / pre - 1).astype(np.float32),
        "up_body": close >= opn,
        "amt20": amt20.astype(np.float32),
        "sig_a": sig_a,
        "shape_b": shape_b,
        "sig_c": sig_c,
        "sig_d": sig_d,
        "a_ret": a_ret.astype(np.float32),
        "a_stuck": _ahead(stuck, 1, False),
        "cc1": np.where(a_ok, _ahead(adj, 1, np.nan) / adj - 1, np.nan).astype(np.float32),
        "close": close.astype(np.float32),
        "limit_price": up.astype(np.float32),
    }
    for k in HORIZONS:
        ok = _ahead(cal, 1 + k, 10**9) - cal <= k + 11
        out[f"r{k}"] = np.where(ok, _ahead(adj, 1 + k, np.nan) / buy - 1, np.nan).astype(np.float32)
        out[f"stuck{k}"] = _ahead(stuck, 1 + k, False)
    return pd.DataFrame(out)


def load_signals(dirs: list[Path]) -> pd.DataFrame:
    frames = {}
    for name in sorted({p.name for d in dirs for p in d.glob("*.csv")}):
        parts = [
            pd.read_csv(d / name, usecols=COLS, dtype={"date": str, "code": str})
            for d in dirs
            if (d / name).exists()
        ]
        parts = [x for x in parts if len(x)]
        if parts:
            frames[name] = pd.concat(parts, ignore_index=True).drop_duplicates("date")
    return signals_from_frames(frames.values())


def signals_from_frames(frames) -> pd.DataFrame:
    frames = [f.sort_values("date") for f in frames]
    days = sorted(set().union(*(set(f.date[f.tradestatus == 1]) for f in frames)))
    order = {d: i for i, d in enumerate(days)}
    parts = [stock_signals(f, order) for f in frames]
    return pd.concat([p for p in parts if len(p)], ignore_index=True)


def add_capacity(rows: pd.DataFrame) -> pd.DataFrame:
    """规则 B 的容量条件：20 日均额 ≥ 10 亿元，且在同一申万二级行业样本股票里排前 3。"""
    out = rows.copy()
    pool = out[out.eligible & out.l2.notna() & out.amt20.notna()]
    rank = pool.groupby(["date", "l2"])["amt20"].rank(ascending=False, method="min")
    out["amt_rank"] = rank.reindex(out.index)
    big = out.amt20 >= AMOUNT_MIN
    out["sig_b_loose"] = out.shape_b & big
    out["sig_b"] = out.sig_b_loose & (out.amt_rank <= AMOUNT_RANK)
    return out


def boot_mean(daily: pd.Series, level: float) -> dict:
    """daily 以日期为索引；按月整块重抽，返回均值的区间。"""
    daily = daily.dropna()
    if daily.empty:
        return {"n": 0}
    months = sorted(set(daily.index.str[:7]))
    pos = {m: i for i, m in enumerate(months)}
    idx = np.array([pos[m] for m in daily.index.str[:7]])
    total, count = np.zeros(len(months)), np.zeros(len(months))
    np.add.at(total, idx, daily.to_numpy(float))
    np.add.at(count, idx, 1)
    draw = np.random.default_rng(SEED).integers(0, len(months), (DRAWS, len(months)))
    with np.errstate(invalid="ignore", divide="ignore"):
        stat = total[draw].sum(1) / count[draw].sum(1)
    stat = stat[np.isfinite(stat)]
    lo, hi = (1 - level) / 2, 1 - (1 - level) / 2
    return {
        "n": int(len(daily)),
        "months": len(months),
        "point": float(daily.mean()),
        "ci": [float(np.quantile(stat, lo)), float(np.quantile(stat, hi))],
    }


def _segments(s: pd.Series) -> list[float | None]:
    out = []
    for a, b in SEGMENTS:
        part = s[(s.index >= a) & (s.index <= b)].dropna()
        out.append(float(part.mean()) if len(part) else None)
    return out


def judge(excess: pd.Series, absolute: pd.Series) -> dict:
    """登记里的两条判定：当日超额是否可分辨为正；扣成本后的当日绝对涨跌幅是否为正。"""
    test = boot_mean(excess, LEVEL)
    segs = _segments(excess)
    distinguishable = bool(
        test["n"] >= MIN_DAYS and test["ci"][0] > 0 and all(s is not None and s > 0 for s in segs)
    )
    net = absolute - COST
    net_test = boot_mean(net, 0.95)
    net_segs = _segments(net)
    net_positive = bool(
        net_test["n"] > 0
        and net_test["ci"][0] > 0
        and all(s is not None and s > 0 for s in net_segs)
    )
    verdict = (
        "可以参与"
        if distinguishable and net_positive
        else "有超额但扣成本后不赚钱"
        if distinguishable
        else "没有可分辨的超额"
    )
    return {
        "excess": {**test, "segments": segs},
        "net": {**net_test, "segments": net_segs},
        "distinguishable": distinguishable,
        "net_positive": net_positive,
        "verdict": verdict,
    }


def evaluate(picks: pd.DataFrame, pool: pd.DataFrame, ret: str, bench: str) -> dict:
    """picks 为某条规则选出的行，pool 为计算基准的全部样本行。"""
    picks = picks[picks[ret].notna()]
    if picks.empty:
        return {"trades": 0, **judge(pd.Series(dtype=float), pd.Series(dtype=float))}
    market = pool.groupby("date")[bench].median()
    industry = pool[pool.l2.notna()].groupby(["date", "l2"])[bench].median().rename("_ind")
    daily = picks.groupby("date")[ret].mean().astype(float)
    excess = daily - market.reindex(daily.index).astype(float)
    with_ind = picks.join(industry, on=["date", "l2"])
    yearly = (daily - COST).groupby(daily.index.str[:4]).mean()
    return {
        "trades": int(len(picks)),
        "per_day": float(picks.groupby("date").size().mean()),
        "win_rate_net": float((picks[ret] - COST > 0).mean()),
        "trade_mean": float(picks[ret].mean()),
        "trade_median": float(picks[ret].median()),
        "industry_excess_mean": float((with_ind[ret] - with_ind["_ind"]).mean()),
        "yearly_net": {y: float(v) for y, v in yearly.items()},
        **judge(excess, daily),
    }


def _brief(picks: pd.DataFrame, pool: pd.DataFrame, ret: str, bench: str) -> dict:
    full = evaluate(picks, pool, ret, bench)
    keys = ("trades", "win_rate_net", "trade_mean", "trade_median")
    out = {k: full.get(k) for k in keys}
    out["days"] = full["excess"].get("n")
    out["excess_mean"] = full["excess"].get("point")
    out["net_mean"] = full["net"].get("point")
    return out


def summarise(rows: pd.DataFrame) -> dict:
    rows = add_capacity(rows)
    rows = rows[(rows.date >= START) & (rows.date <= END) & rows.eligible]
    pool = rows[rows.buyable]
    tests, desc = {}, {}

    a = rows[rows.sig_a]
    tests["A"] = evaluate(a, rows, "a_ret", "cc1")
    desc["A"] = {
        "sealed": _brief(a[a.limit], rows, "a_ret", "cc1"),
        "broke": _brief(a[~a.limit], rows, "a_ret", "cc1"),
        "prev_streak_1": _brief(a[a.prev_streak == 1], rows, "a_ret", "cc1"),
        "prev_streak_2": _brief(a[a.prev_streak == 2], rows, "a_ret", "cc1"),
        "prev_streak_3plus": _brief(a[a.prev_streak >= 3], rows, "a_ret", "cc1"),
        "stuck_share": float(a.a_stuck.mean()) if len(a) else None,
    }

    b = pool[pool.sig_b]
    tests["B"] = evaluate(b, pool, "r5", "r5")
    desc["B"] = {f"hold_{k}": _brief(b, pool, f"r{k}", f"r{k}") for k in HORIZONS}
    desc["B"]["no_rank_hold_5"] = _brief(pool[pool.sig_b_loose], pool, "r5", "r5")
    desc["B"]["unbuyable_share"] = (
        float(1 - rows[rows.sig_b].buyable.mean()) if rows.sig_b.any() else None
    )

    c = pool[pool.sig_c]
    tests["C"] = evaluate(c, pool, "r1", "r1")
    desc["C"] = {
        "streak_2_3": _brief(c[c.prev_streak <= 3], pool, "r1", "r1"),
        "streak_4plus": _brief(c[c.prev_streak >= 4], pool, "r1", "r1"),
        "up_body": _brief(c[c.up_body], pool, "r1", "r1"),
        "down_body": _brief(c[~c.up_body], pool, "r1", "r1"),
        "ret_gt_m2": _brief(c[c.ret > -0.02], pool, "r1", "r1"),
        "ret_m5_m2": _brief(c[(c.ret <= -0.02) & (c.ret >= -0.05)], pool, "r1", "r1"),
        "ret_lt_m5": _brief(c[c.ret < -0.05], pool, "r1", "r1"),
        "unbuyable_share": float(1 - rows[rows.sig_c].buyable.mean()) if rows.sig_c.any() else None,
        "stuck_share": float(c.stuck1.mean()) if len(c) else None,
    }

    d = pool[pool.sig_d]
    tests["D"] = evaluate(d, pool, "r1", "r1")
    desc["D"] = {f"hold_{k}": _brief(d, pool, f"r{k}", f"r{k}") for k in (1, 3, 5)}
    desc["D"]["unbuyable_share"] = (
        float(1 - rows[rows.sig_d].buyable.mean()) if rows.sig_d.any() else None
    )
    desc["D"]["stuck_share"] = float(d.stuck1.mean()) if len(d) else None

    for key, rule in RULES.items():
        tests[key]["name"] = rule["name"]
    return {
        "version": VERSION,
        "range": [START, END],
        "level": LEVEL,
        "cost": COST,
        "tests": tests,
        "descriptive": desc,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stocks", type=Path, nargs="+", required=True)
    parser.add_argument(
        "--industry", type=Path, default=Path("data/market/sw_industry_history.csv")
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = load_signals(args.stocks)
    rows = attach_industry(rows, pd.read_csv(args.industry, dtype=str))
    result = summarise(rows)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v["verdict"] for k, v in result["tests"].items()}, ensure_ascii=False))


if __name__ == "__main__":
    main()
