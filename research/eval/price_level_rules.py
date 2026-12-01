"""预登记检验 price_level_rules_v1：回踩 / 突破 / 反弹减仓三条价位规则。

登记见 docs/preregistration_price_level_rules.md。只读 baostock 逐股日线目录（可给多个，按日期拼接）。
每次只算一个时间段；校准段、测试段必须显式给出开发段选定的参数。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .limit_up_rebound import limit_pct, limit_price

SEGMENTS = {
    "dev": ("2014-11-01", "2018-11-30"),
    "cal": ("2019-01-02", "2021-07-30"),
    "test": ("2022-01-04", "2025-08-29"),
}
GRID_N, GRID_K = (10, 20, 60), (0.5, 1.0, 1.5)
DEFAULT = (20, 1.0)
HOLD, COST, GAP_DAYS = 20, 0.003, 45
SEED, DRAWS = 20261201, 2000
DEEP, REBOUND_START, REBOUND_END, MIN_REBOUNDS = 0.35, 0.15, 0.12, 5


def rebound_triggers(close, high, low, deep) -> np.ndarray:
    """R3：深跌后的反弹段状态机，返回触发日的布尔数组。15% / 12% 都按收盘价判断。"""
    out = np.zeros(len(close), dtype=bool)
    done: list[float] = []
    armed = in_rebound = fired = False
    lo = peak = start = np.inf
    for t in range(len(close)):
        if in_rebound:
            peak = max(peak, high[t])
            if close[t] <= peak * (1 - REBOUND_END):
                done.append(peak / start - 1)
                in_rebound = armed = False
                lo = np.inf
                continue
        else:
            armed = armed or bool(deep[t])
            if not armed:
                continue
            lo = min(lo, low[t])
            if close[t] < lo * (1 + REBOUND_START):
                continue
            in_rebound, fired, start, peak = True, False, lo, high[t]
        if not fired and len(done) >= MIN_REBOUNDS and close[t] / start - 1 >= float(np.median(done)):
            out[t] = fired = True
    return out


def sell_open(day: int, open_, sellable) -> float | None:
    """day 起第一个开盘没有跌停的交易日的开盘价；数据走完仍卖不掉返回 None。"""
    while day < len(open_):
        if sellable[day]:
            return float(open_[day])
        day += 1
    return None


def trade_return(buy: int, stop: float, target: float | None, open_, high, close, sellable) -> tuple[float, bool] | None:
    """R1 / R2 的一笔交易：buy 日开盘买入，返回（扣成本前收益，是否止损）。

    买入当日不能卖出（T+1）：止损从买入日收盘起判断，次日开盘卖；止盈从买入次日起判断。"""
    entry, half, proceeds = open_[buy], False, 0.0
    last = buy + HOLD - 1
    for day in range(buy, last + 1):
        if day > buy and not half and target is not None and high[day] >= target:
            proceeds += 0.5 * max(target, open_[day])
            half = True
        if day == last:
            return (proceeds + (0.5 if half else 1.0) * close[day]) / entry - 1, False
        if close[day] < stop:
            price = sell_open(day + 1, open_, sellable)
            if price is None:
                return None
            return (proceeds + (0.5 if half else 1.0) * price) / entry - 1, True
    return None


def stock_rows(frame: pd.DataFrame, start: str, end: str, params: list[tuple[int, float]]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """一只股票在 [start, end] 内的（对照行, 事件行）。frame 为该股按日期排序的原始日线。"""
    f = frame[(frame.tradestatus == 1) & (frame.volume > 0) & (frame.preclose > 0)].reset_index(drop=True)
    empty = pd.DataFrame()
    if len(f) < 250 + HOLD + 2:
        return empty, empty
    code, dates = f.code.iloc[0], f.date.to_numpy()
    raw_open, raw_close, preclose = f.open.to_numpy(), f.close.to_numpy(), f.preclose.to_numpy()
    close = (raw_close / preclose).cumprod()
    scale = close / raw_close
    open_, high, low = raw_open * scale, f.high.to_numpy() * scale, f.low.to_numpy() * scale
    pct = np.array([limit_pct(code, d) for d in dates])
    up = np.array([limit_price(p, q) for p, q in zip(preclose, pct, strict=True)])
    down = np.array([limit_price(p, -q) for p, q in zip(preclose, pct, strict=True)])
    buyable, sellable = raw_open < up - 1e-9, raw_open > down + 1e-9
    n = len(f)
    days = pd.to_datetime(dates)
    ok = np.zeros(n, dtype=bool)
    idx = np.arange(250, n - HOLD)
    ok[idx] = (
        (dates[idx] >= start) & (dates[idx] <= end) & (f.isST.to_numpy()[idx] != 1)
        & ((days[idx + HOLD] - days[idx]).days <= GAP_DAYS)
    )
    if not ok.any():
        return empty, empty
    r20 = np.full(n, np.nan)
    r20[idx] = close[idx + HOLD] / open_[idx + 1] - 1
    can_buy = np.zeros(n, dtype=bool)
    can_buy[idx] = buyable[idx + 1]
    series = pd.Series
    high250 = series(close).rolling(250, min_periods=250).max().to_numpy()
    deep = close <= high250 * (1 - DEEP)
    amp = series((high - low) / close).rolling(20, min_periods=20).mean().to_numpy()
    prev_close = np.roll(close, 1)
    events = []

    def add(rule, n_days, k, i, ret, stopped):
        events.append((dates[i], code, rule, n_days, k, ret, r20[i], bool(can_buy[i]), stopped))

    windows = {w: (series(high).rolling(w, min_periods=w).max().shift(1).to_numpy(),
                   series(low).rolling(w, min_periods=w).min().shift(1).to_numpy())
               for w in {p[0] for p in params} | {60}}
    h60 = windows[60][0]
    for n_days, k in params:
        hn, ln = windows[n_days]
        raw1 = (close >= ln) & (close <= ln * (1 + k * amp)) & (close > prev_close)
        last_hit = -10**9
        above = close > hn
        first_break = above & ~np.roll(above, 1)
        for i in np.flatnonzero(raw1 | first_break):
            if raw1[i]:
                fresh = i - last_hit > 10
                last_hit = i if fresh else last_hit
                if fresh and ok[i]:
                    res = trade_return(i + 1, ln[i], hn[i], open_, high, close, sellable) if can_buy[i] else None
                    add("R1", n_days, k, i, res[0] - COST if res else np.nan, bool(res and res[1]))
            if first_break[i] and ok[i] and i > 0:
                target = h60[i] if h60[i] > open_[i + 1] else None
                res = (trade_return(i + 1, hn[i] * (1 - k * amp[i]), target, open_, high, close, sellable)
                       if can_buy[i] else None)
                add("R2", n_days, k, i, res[0] - COST if res else np.nan, bool(res and res[1]))
    r3 = rebound_triggers(close, high, low, np.nan_to_num(deep, nan=0).astype(bool))
    for i in np.flatnonzero(r3 & ok):
        sell = next((d for d in range(i + 1, n - HOLD + 1) if sellable[d]), None)
        ret = close[sell + HOLD - 1] / open_[sell] - 1 if sell is not None else np.nan
        events.append((dates[i], code, "R3", 0, 0.0, ret, r20[i], sell is not None, False))
    base = pd.DataFrame({"date": dates[ok], "code": code, "r20": r20[ok], "buyable": can_buy[ok], "deep": deep[ok]})
    cols = ["date", "code", "rule", "n", "k", "ret", "r20", "tradable", "stopped"]
    return base, pd.DataFrame(events, columns=cols)


def regimes(index_bars: dict) -> pd.Series:
    close = pd.Series(index_bars["close"], index=index_bars["dates"], dtype=float)
    drawdown = close / close.rolling(250, min_periods=250).max() - 1
    bull = (drawdown > -0.10) & (close > close.rolling(250, min_periods=250).mean())
    return pd.Series(np.where(drawdown <= -0.20, "bear", np.where(bull, "bull", "range")), index=close.index)


def block(sub: pd.DataFrame) -> dict:
    if sub.empty:
        return {"n": 0}
    rng = np.random.default_rng(SEED)
    groups = [g.to_numpy() for _, g in sub.groupby("month").excess]
    means = [np.concatenate([groups[j] for j in rng.integers(0, len(groups), len(groups))]).mean()
             for _ in range(DRAWS)]
    return {"n": int(len(sub)), "months": len(groups), "excess_mean": float(sub.excess.mean()),
            "excess_median": float(sub.excess.median()),
            "excess_ci95": [float(np.quantile(means, 0.025)), float(np.quantile(means, 0.975))],
            "positive_share": float((sub.excess > 0).mean())}


def summarise(base: pd.DataFrame, events: pd.DataFrame, regime: pd.Series, judge: bool) -> dict:
    """一条规则的一组参数：对照为同日没触发、可买入的股票持有 20 日的中位数（R3 限深跌股票）。"""
    rule = events.rule.iloc[0]
    hit = base.merge(events[["date", "code"]].assign(hit=True), on=["date", "code"], how="left").hit.notna().to_numpy()
    pool = base[~hit & base.buyable & (base.deep if rule == "R3" else True)]
    control = pool.groupby("date").r20.median().rename("ctl")
    ev = events[events.tradable & events.ret.notna()].join(control, on="date").dropna(subset=["ctl"])
    sign = -1 if rule == "R3" else 1
    ev = ev.assign(excess=sign * (ev.ret - ev.ctl), month=ev.date.str[:7], regime=ev.date.map(regime),
                   hold20=sign * (ev.r20 - (COST if rule != "R3" else 0) - ev.ctl))
    main = block(ev)
    by_regime = {r: block(ev[ev.regime == r]) for r in ("bull", "bear", "range")}
    out = {"rule": rule, "n_param": int(events.n.iloc[0]), "k_param": float(events.k.iloc[0]),
           "events_all": int(len(events)), "untradable_share": float(1 - events.tradable.mean()),
           "main": main, "by_regime": by_regime,
           "hold20_excess_mean": float(ev.hold20.mean()) if len(ev) else None,
           "stop_share": float(ev.stopped.mean()) if len(ev) else None,
           "worst_return": float(ev.ret.min()) if len(ev) else None,
           "by_year": {y: block(g) for y, g in ev.groupby(ev.date.str[:4])}}
    if judge:
        counted = [b for b in by_regime.values() if b["n"] >= 50]
        out["passed"] = bool(
            main["n"] >= 200 and main["excess_mean"] > 0 and main["excess_ci95"][0] > 0
            and main["positive_share"] >= 0.55
            and sum(b["excess_mean"] > 0 for b in counted) >= 2
            and not any(b["excess_ci95"][1] < 0 for b in counted)
        )
    return out


def choose(results: list[dict]) -> dict:
    """开发段选参：平均超额最高的一组；与默认组相差不到 0.2 个百分点时用默认组。"""
    best = max(results, key=lambda r: r["main"].get("excess_mean", -np.inf))
    default = next(r for r in results if (r["n_param"], r["k_param"]) == DEFAULT)
    return default if best["main"]["excess_mean"] - default["main"]["excess_mean"] < 0.002 else best


def load(dirs: list[Path]):
    names = sorted({p.name for d in dirs for p in d.glob("*.csv")})
    for name in names:
        parts = [pd.read_csv(d / name, dtype={"date": str, "code": str}) for d in dirs if (d / name).exists()]
        frame = pd.concat([p for p in parts if len(p)], ignore_index=True) if any(len(p) for p in parts) else None
        if frame is not None:
            yield frame.drop_duplicates("date").sort_values("date")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stocks", type=Path, nargs="+", required=True)
    parser.add_argument("--index", type=Path, default=Path("web/mock/data/sh000001_bars.json"))
    parser.add_argument("--segment", choices=sorted(SEGMENTS), required=True)
    parser.add_argument("--r1", type=float, nargs=2, metavar=("N", "K"))
    parser.add_argument("--r2", type=float, nargs=2, metavar=("N", "K"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    dev = args.segment == "dev"
    if not dev and not (args.r1 and args.r2):
        parser.error("校准段、测试段必须给出开发段选定的 --r1 N K 和 --r2 N K")
    start, end = SEGMENTS[args.segment]
    locked = {"R1": (int(args.r1[0]), args.r1[1]), "R2": (int(args.r2[0]), args.r2[1])} if not dev else {}
    params = [(n, k) for n in GRID_N for k in GRID_K] if dev else sorted(set(locked.values()))
    bases, events = [], []
    for frame in load(args.stocks):
        base, ev = stock_rows(frame, start, end, params)
        if len(base):
            bases.append(base)
        if len(ev):
            events.append(ev)
    base, events = pd.concat(bases, ignore_index=True), pd.concat(events, ignore_index=True)
    regime = regimes(json.loads(args.index.read_text(encoding="utf-8")))
    judge = args.segment == "test"
    result = {"schema": "price_level_rules_v1", "segment": args.segment, "window": [start, end],
              "stock_days": int(len(base)), "rules": {}}
    for rule in ("R1", "R2", "R3"):
        groups = [g for key, g in events[events.rule == rule].groupby(["n", "k"])
                  if dev or rule == "R3" or key == locked[rule]]
        results = [summarise(base, g, regime, judge) for g in groups]
        if rule == "R3":
            result["rules"][rule] = results[0] if results else {"main": {"n": 0}}
        elif dev:
            result["rules"][rule] = {"grid": results, "chosen": choose(results)}
        else:
            result["rules"][rule] = results[0]
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    brief = {r: (v["chosen"] if "chosen" in v else v) for r, v in result["rules"].items()}
    print(json.dumps({r: {k: v.get(k) for k in ("n_param", "k_param", "main", "passed")} for r, v in brief.items()},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
