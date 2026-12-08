"""预登记检验 holding_situation_v1：情况格子的描述统计 + 四条改写规则 H1–H4。

登记见 docs/preregistration_holding_situation.md。成交、涨跌停、成本、对照的口径沿用 price_level_rules。
每次只算一个时间段；开发段之外必须显式给出选定的 B。
"""

from __future__ import annotations

import argparse
import json
from functools import partial
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd

from ..features.chan_structure import chan
from .limit_up_rebound import limit_pct, limit_price
from .price_level_rules import COST, GAP_DAYS, HOLD, load, regimes, trade_return

SEGMENTS = {
    "dev": ("2014-11-01", "2018-11-30"),
    "cal": ("2019-01-02", "2021-07-30"),
    "cal2": ("2022-01-04", "2025-08-29"),
    "judge": ("2025-10-09", None),
    "full": ("2014-11-01", None),  # 只出情况格子的描述统计，不出规则结果
}
RULES = ("H1", "H2", "H3", "H4")
SELL_RULES = ("H2", "H4")
GRID_B, DEFAULT_B = (2, 3), 3
RANGE_WINDOW, R1_N, R1_K, DEDUP = 120, 10, 1.5, 10
SEED, DRAWS, ALPHA = 20261208, 2000, 0.05 / 4
POSITIONS, CENTERS, DIRECTIONS = ("lower", "middle", "upper"), ("none", "below", "inside", "above"), ("down", "up")


def cell_of(close, high, low, zg, zd, direction) -> np.ndarray:
    """情况格子编号 = 区间位置 × 8 + 相对中枢 × 2 + 最近一笔方向；缺数据或没有已确认的笔为 -1。"""
    top = pd.Series(high).rolling(RANGE_WINDOW, min_periods=RANGE_WINDOW).max().to_numpy()
    bottom = pd.Series(low).rolling(RANGE_WINDOW, min_periods=RANGE_WINDOW).min().to_numpy()
    with np.errstate(invalid="ignore", divide="ignore"):
        p = (close - bottom) / (top - bottom)
    position = np.where(p < 1 / 3, 0, np.where(p > 2 / 3, 2, 1))
    centre = np.where(np.isnan(zg), 0, np.where(close < zd, 1, np.where(close > zg, 3, 2)))
    cell = position * 8 + centre * 2 + (direction == 1)
    return np.where(np.isnan(p) | (direction == 0), -1, cell).astype(np.int8)


def cell_name(cell: int) -> str:
    return f"{POSITIONS[cell // 8]}|{CENTERS[cell % 8 // 2]}|{DIRECTIONS[cell % 2]}"


def fresh(mask: np.ndarray) -> np.ndarray:
    """去掉此前 DEDUP 个交易日内已经触发过的。"""
    out, last = np.zeros(len(mask), dtype=bool), -10**9
    for i in np.flatnonzero(mask):
        if i - last > DEDUP:
            out[i], last = True, i
    return out


def stock_rows(frame: pd.DataFrame, start: str, end: str, grid: tuple[int, ...], bear_days: frozenset):
    """一只股票在 [start, end] 内的（对照行, 事件行）；每个 B 各一份，用列 b 区分。"""
    f = frame[(frame.tradestatus == 1) & (frame.volume > 0) & (frame.preclose > 0)].reset_index(drop=True)
    if len(f) < 250 + HOLD + 2:
        return None
    code, dates = f.code.iloc[0], f.date.to_numpy()
    raw_open, raw_close, preclose = f.open.to_numpy(), f.close.to_numpy(), f.preclose.to_numpy()
    close = (raw_close / preclose).cumprod()
    scale = close / raw_close
    open_, high, low = raw_open * scale, f.high.to_numpy() * scale, f.low.to_numpy() * scale
    n = len(f)
    days = pd.to_datetime(dates)
    ok = np.zeros(n, dtype=bool)
    idx = np.arange(250, n - HOLD)
    ok[idx] = (
        (dates[idx] >= start) & (dates[idx] <= end) & (f.isST.to_numpy()[idx] != 1)
        & ((days[idx + HOLD] - days[idx]).days <= GAP_DAYS)
    )
    if not ok.any():
        return None
    pct = np.array([limit_pct(code, d) for d in dates])
    up = np.array([limit_price(p, q) for p, q in zip(preclose, pct, strict=True)])
    down = np.array([limit_price(p, -q) for p, q in zip(preclose, pct, strict=True)])
    buyable, sellable = raw_open < up - 1e-9, raw_open > down + 1e-9
    r20, r20c, deep_dd = np.full(n, np.nan), np.full(n, np.nan), np.zeros(n, dtype=bool)
    r20[idx] = close[idx + HOLD] / open_[idx + 1] - 1
    r20c[idx] = close[idx + HOLD] / close[idx] - 1
    for i in np.flatnonzero(ok):
        path = close[i:i + HOLD + 1]
        deep_dd[i] = (path / np.maximum.accumulate(path)).min() < 0.85
    can_buy = np.zeros(n, dtype=bool)
    can_buy[idx] = buyable[idx + 1]
    amp = pd.Series((high - low) / close).rolling(20, min_periods=20).mean().to_numpy()
    floor_n = pd.Series(low).rolling(R1_N, min_periods=R1_N).min().shift(1).to_numpy()
    prev = np.roll(close, 1)
    with np.errstate(invalid="ignore"):
        pullback = fresh((close >= floor_n) & (close <= floor_n * (1 + R1_K * amp)) & (close > prev))
    not_bear = np.array([d not in bear_days for d in dates])
    bases, events = [], []
    for b in grid:
        s = chan(high, low, b)
        zg, zd = s["zg"], s["zd"]
        with np.errstate(invalid="ignore"):
            below = close < zd
            broke = fresh(below & (prev >= zd) & (np.arange(n) > 0))
        hits = {"H1": s["buy3"], "H2": s["sell3"], "H3": pullback & not_bear & ~below, "H4": broke}
        for rule, mask in hits.items():
            for i in np.flatnonzero(mask & ok):
                stopped = False
                if rule in SELL_RULES:
                    sell = next((d for d in range(i + 1, n - HOLD + 1) if sellable[d]), None)
                    ret = close[sell + HOLD - 1] / open_[sell] - 1 if sell is not None else np.nan
                    tradable = sell is not None
                else:
                    tradable = bool(can_buy[i])
                    stop = zg[i] if rule == "H1" else floor_n[i]
                    res = trade_return(i + 1, stop, None, open_, high, close, sellable) if tradable else None
                    ret, stopped = (res[0] - COST, res[1]) if res else (np.nan, False)
                events.append((dates[i], code, b, rule, ret, r20[i], tradable, stopped))
        cell = cell_of(close, high, low, zg, zd, s["direction"])
        base = pd.DataFrame({"date": dates[ok], "code": code, "b": b, "r20": r20[ok], "buyable": can_buy[ok],
                             "cell": cell[ok], "r20c": r20c[ok], "dd15": deep_dd[ok]})
        for rule, mask in hits.items():
            base[rule] = mask[ok]
        bases.append(base)
    cols = ["date", "code", "b", "rule", "ret", "r20", "tradable", "stopped"]
    return pd.concat(bases, ignore_index=True), pd.DataFrame(events, columns=cols)


def block(sub: pd.DataFrame, alpha: float) -> dict:
    if sub.empty:
        return {"n": 0}
    rng = np.random.default_rng(SEED)
    groups = [g.to_numpy() for _, g in sub.groupby("month").excess]
    means = [np.concatenate([groups[j] for j in rng.integers(0, len(groups), len(groups))]).mean()
             for _ in range(DRAWS)]
    return {"n": int(len(sub)), "months": len(groups), "excess_mean": float(sub.excess.mean()),
            "excess_median": float(sub.excess.median()),
            "excess_ci": [float(np.quantile(means, alpha / 2)), float(np.quantile(means, 1 - alpha / 2))],
            "ci_level": 1 - alpha, "positive_share": float((sub.excess > 0).mean())}


def summarise(rule: str, base: pd.DataFrame, events: pd.DataFrame, regime: pd.Series, judge: bool) -> dict:
    if events.empty:
        return {"rule": rule, "events_all": 0, "main": {"n": 0}, **({"passed": False} if judge else {})}
    control = base[~base[rule] & base.buyable].groupby("date").r20.median().rename("ctl")
    ev = events[events.tradable & events.ret.notna()].join(control, on="date").dropna(subset=["ctl"])
    sign = -1 if rule in SELL_RULES else 1
    ev = ev.assign(excess=sign * (ev.ret - ev.ctl), month=ev.date.str[:7], regime=ev.date.map(regime),
                   hold20=sign * (ev.r20 - (0 if rule in SELL_RULES else COST) - ev.ctl))
    main = block(ev, ALPHA)
    by_regime = {r: block(ev[ev.regime == r], 0.05) for r in ("bull", "bear", "range")}
    out = {"rule": rule, "events_all": int(len(events)), "untradable_share": float(1 - events.tradable.mean()),
           "main": main, "by_regime": by_regime,
           "hold20_excess_mean": float(ev.hold20.mean()) if len(ev) else None,
           "stop_share": float(ev.stopped.mean()) if len(ev) else None,
           "worst_return": float(ev.ret.min()) if len(ev) else None,
           "by_year": {y: block(g, 0.05) for y, g in ev.groupby(ev.date.str[:4])}}
    if judge:
        counted = [x for x in by_regime.values() if x["n"] >= 50]
        out["passed"] = bool(
            main["n"] >= 200 and main["excess_mean"] > 0 and main["excess_ci"][0] > 0
            and main["positive_share"] >= 0.55
            and not any(x["excess_mean"] < 0 and x["excess_ci"][1] < 0 for x in counted)
        )
    return out


def describe(sub: pd.DataFrame) -> dict:
    if sub.empty:
        return {"n": 0}
    q25, q50, q75 = np.quantile(sub.r20c, [0.25, 0.5, 0.75])
    return {"n": int(len(sub)), "median": float(q50), "q25": float(q25), "q75": float(q75),
            "down_share": float((sub.r20c < 0).mean()), "dd15_share": float(sub.dd15.mean()),
            **({"rel_median": float(sub.rel.median()), "below_market_share": float((sub.rel < 0).mean())} if "rel" in sub else {})}


def cell_table(base: pd.DataFrame, regime: pd.Series) -> dict:
    # 同日对照：每个股票日减去当天全部合格股票的 20 日涨跌中位数，避免某种情况集中在某些日期时和别的日期比
    base = base.assign(regime=base.date.map(regime), rel=base.r20c - base.groupby("date").r20c.transform("median"))
    out = {}
    for name, sub in [("all", base)] + [(r, base[base.regime == r]) for r in ("bull", "bear", "range")]:
        cells = {cell_name(c): describe(g) for c, g in sub[sub.cell >= 0].groupby("cell")}
        out[name] = {"every_stock_day": describe(sub), "cells": cells}
    return out


def choose_b(per_b: dict) -> int:
    """开发段选 B：四条规则“超额 > 0 占比”的平均值更高的；相差不到 0.5 个百分点用默认值。"""
    score = {b: float(np.mean([r["main"].get("positive_share", 0.0) for r in rules.values()]))
             for b, rules in per_b.items()}
    best = max(score, key=score.get)
    return DEFAULT_B if score[best] - score[DEFAULT_B] < 0.005 else best


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stocks", type=Path, nargs="+", required=True)
    parser.add_argument("--index", type=Path, default=Path("web/mock/data/sh000001_bars.json"))
    parser.add_argument("--segment", choices=sorted(SEGMENTS), required=True)
    parser.add_argument("--b", type=int, choices=GRID_B)
    parser.add_argument("--end", help="判定段的最后一个信号日（运行日前第 21 个交易日）")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    dev, judge, full = args.segment == "dev", args.segment == "judge", args.segment == "full"
    if not dev and args.b is None:
        parser.error("开发段之外必须给出选定的 --b")
    if (judge or full) and not args.end:
        parser.error("判定段和全样本描述统计必须给出 --end")
    start, end = SEGMENTS[args.segment][0], args.end if judge or full else SEGMENTS[args.segment][1]
    grid = GRID_B if dev else (args.b,)
    regime = regimes(json.loads(args.index.read_text(encoding="utf-8")))
    if (judge or full) and regime.index[-1] < end:
        parser.error(f"指数日线只到 {regime.index[-1]}，不够判定段")
    bear_days = frozenset(regime.index[regime == "bear"])
    work = partial(stock_rows, start=start, end=end, grid=grid, bear_days=bear_days)
    with Pool(args.workers) as pool:
        rows = [r for r in pool.imap_unordered(work, load(args.stocks), chunksize=16) if r is not None]
    base = pd.concat([r[0] for r in rows], ignore_index=True)
    events = pd.concat([r[1] for r in rows], ignore_index=True)
    if full:
        result = {"schema": "holding_situation_v1", "segment": "full", "window": [start, end], "b": args.b,
                  "stock_days": int(len(base)), "cells": cell_table(base, regime)}
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return
    per_b = {b: {rule: summarise(rule, base[base.b == b], events[(events.b == b) & (events.rule == rule)],
                                 regime, judge) for rule in RULES} for b in grid}
    chosen = choose_b(per_b) if dev else args.b
    result = {"schema": "holding_situation_v1", "segment": args.segment, "window": [start, end], "b": chosen,
              "stock_days": int((base.b == chosen).sum()), "rules": per_b[chosen],
              "cells": cell_table(base[base.b == chosen], regime)}
    if dev:
        result["grid"] = {str(b): {rule: r["main"] for rule, r in rules.items()} for b, rules in per_b.items()}
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"b": chosen, **{rule: {k: r.get(k) for k in ("main", "passed")}
                                      for rule, r in result["rules"].items()}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
