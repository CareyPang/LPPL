"""预登记 lppls_stock_screen_v1：粗筛后跑个股 LPPLS，信号组对比同日粗筛通过但拟合不合格的对照组。

分两步：`fit` 生成每个截止日的粗筛名单、拟合置信度和之后的收益（可续跑）；`score` 按登记口径出统计与判定。
S1（cn）须在 LPPLS_SIGN=neg 下运行，S2/S3（hk/us）须在 pos 下运行。
"""
from __future__ import annotations

import argparse
import json
import os
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd

SEGMENTS = {"dev": ("2014-11-01", "2018-11-30"), "cal": ("2019-01-01", "2021-07-31"), "test": ("2022-01-01", "2025-05-31")}
MARKETS = {
    "cn": {"sign": "neg", "side": 1, "cost": 0.003, "borrow": 0.0, "amount": 5e7, "amount_days": 20},
    "hk": {"sign": "pos", "side": -1, "cost": 0.004, "borrow": 0.03, "amount": 1e8, "amount_days": 20},
    "us": {"sign": "pos", "side": -1, "cost": 0.001, "borrow": 0.03, "top": 500, "amount_days": 60, "min_price": 5.0},
}
HOLD, EXTRA_HOLDS, MIN_BARS, YEAR = 60, (20, 120), 500, 250
DROP, RISE, CAP = 0.35, 0.50, 300
JUMP = 0.40  # 美股：截止日前 500 根里有单日复权涨跌 ≥ 40% 的不进粗筛（复权因子漏记拆股）
GRID_C, DEFAULT_C, TIE = (0.2, 0.35, 0.5), 0.5, 0.003
SEED, DRAWS = 20261201, 2000
SCALES = {"conf_6_12": (127, 252), "conf_12_24": (253, 504)}


def month_ends(dates: pd.Index, start: str, end: str) -> list[str]:
    days = pd.Series(sorted(d for d in dates if start <= d <= end))
    return days.groupby(days.str[:7]).max().tolist()


def prepare_cn(frame: pd.DataFrame) -> pd.DataFrame:
    """baostock 不复权日线 → 复权收盘/开盘；保留停牌行用于判断能否成交。"""
    from .limit_up_rebound import limit_pct, limit_price

    f = frame.reset_index(drop=True)
    traded = (f.tradestatus == 1) & (f.volume > 0)
    ratio = (f.close / f.preclose).where(f.preclose > 0, 1.0)
    adj = ratio.cumprod()
    code = f.code.iloc[0]
    up = np.array([limit_price(p, limit_pct(code, d)) for d, p in zip(f.date, f.preclose, strict=True)])
    return pd.DataFrame({
        "date": f.date, "code": f.code, "adj": adj, "open_adj": f.open * adj / f.close, "raw": f.close,
        "amount": f.amount, "traded": traded, "ok": traded & (f.isST == 0),
        "buyable": traded & (f.open < up - 1e-9),
    })


def coarse(frame: pd.DataFrame, market: str, asofs: list[str]) -> pd.DataFrame:
    """截止日的粗筛量与之后收益；只用截止日及以前的数据算筛选量。"""
    cfg = MARKETS[market]
    bars = frame[frame.traded].reset_index(drop=True)
    if len(bars) < MIN_BARS:
        return pd.DataFrame()
    pos = bars.index[bars.date.isin(asofs) & bars.ok]
    pos = pos[pos >= MIN_BARS - 1]
    if not len(pos):
        return pd.DataFrame()
    adj = bars.adj.to_numpy()
    high = bars.adj.rolling(YEAR, min_periods=YEAR).max().to_numpy()
    amount = bars.amount.rolling(cfg["amount_days"], min_periods=cfg["amount_days"]).mean().to_numpy()
    move = bars.adj.pct_change().abs()
    jump = move.rolling(MIN_BARS, min_periods=1).max().to_numpy() >= JUMP
    full = frame.reset_index(drop=True)
    where = pd.Series(full.index, index=full.date)
    rows = []
    for i in pos:
        day = bars.date[i]
        j = int(where[day]) + 1  # 买入日在全部日历行里的位置（含停牌行）
        row = {"date": day, "code": bars.code[i], "raw": bars.raw[i], "amount": amount[i],
               "drop": adj[i] / high[i] - 1, "rise": adj[i] / adj[i - YEAR] - 1, "n_bars": i + 1, "jump": bool(jump[i]),
               "buyable": bool(j < len(full) and full.buyable[j])}
        if j < len(full):
            entry = full.open_adj[j]
            path = full.adj.to_numpy()[j:j + max(EXTRA_HOLDS)]
            for hold in (HOLD, *EXTRA_HOLDS):
                # 主口径 60 日：到期前退市的按最后收盘价；其余持有期不足则不报
                last = min(hold, len(path)) if hold == HOLD else hold
                row[f"r{hold}"] = path[last - 1] / entry - 1 if len(path) >= last else np.nan
            seg = path[:HOLD] / entry - 1
            before = np.concatenate([[adj[i]], path[:HOLD - 1]])[:len(seg)]
            steps = np.abs(path[:HOLD] / before - 1)
            row["jump_ahead"] = bool((steps >= JUMP).any())
            row["worst_up"], row["worst_down"] = float(seg.max()), float(seg.min())
            row["short_window"] = bool(len(full) - j < HOLD)
        rows.append(row)
    return pd.DataFrame(rows)


def screened(table: pd.DataFrame, market: str) -> pd.DataFrame:
    cfg = MARKETS[market]
    if market == "us":
        rank = table.groupby("date").amount.rank(ascending=False, method="first")
        keep = (rank <= cfg["top"]) & (table.raw >= cfg["min_price"]) & (table.rise >= RISE) & ~table.jump
    elif market == "hk":
        keep = (table.amount >= cfg["amount"]) & (table.rise >= RISE)
    else:
        keep = (table.amount >= cfg["amount"]) & (table["drop"] <= -DROP)
    out = []
    for day, group in table[keep].groupby("date"):
        if len(group) > CAP:
            rng = np.random.default_rng([SEED, int(day.replace("-", ""))])
            group = group.sort_values("code").iloc[np.sort(rng.choice(len(group), CAP, replace=False))]
        out.append(group.assign(n_screened=int(keep[table.date == day].sum())))
    return pd.concat(out, ignore_index=True) if out else table.iloc[:0]


_SERIES: dict[str, pd.Series] = {}


def _fit(task: tuple[str, str]) -> dict:
    from ..features.lppls_rules import _derived, grid_rules
    from ..pipeline import stock, universe
    from ..pipeline.daily import fit_asof

    code, day = task
    stock._set_allow_inside()
    logp = _SERIES[code]
    fits = fit_asof(logp, pd.Timestamp(day), tuple(universe.WINDOWS), opt=stock.STOCK_FIT_OPT)
    derived = _derived(fits)
    ok = pd.DataFrame(grid_rules(derived)).g_fco_standard.to_numpy()
    row = {"date": day, "code": code, "n_windows": int(len(derived))}
    for name, (lo, hi) in SCALES.items():
        mask = derived.n.between(lo, hi).to_numpy()
        row[name] = float(ok[mask].mean()) if mask.any() else np.nan
    return row


def run_fits(picked: pd.DataFrame, series: dict[str, pd.Series], out: Path, procs: int) -> pd.DataFrame:
    """按截止日分批拟合并落盘；已有的截止日跳过。"""
    global _SERIES
    _SERIES = series
    out.mkdir(parents=True, exist_ok=True)
    frames = []
    with Pool(procs) as pool:
        for day, group in picked.groupby("date"):
            path = out / f"fit_{day}.csv"
            if not path.exists():
                rows = pool.map(_fit, [(code, day) for code in group.code], chunksize=4)
                pd.DataFrame(rows).to_csv(path.with_suffix(".tmp"), index=False)
                path.with_suffix(".tmp").rename(path)
            frames.append(pd.read_csv(path, dtype={"date": str, "code": str}))
    return pd.concat(frames, ignore_index=True)


def regimes(close: pd.Series) -> pd.Series:
    drawdown = close / close.rolling(YEAR, min_periods=YEAR).max() - 1
    bull = (drawdown > -0.10) & (close > close.rolling(YEAR, min_periods=YEAR).mean())
    return pd.Series(np.where(drawdown <= -0.20, "bear", np.where(bull, "bull", "range")), index=close.index)


def block(sub: pd.DataFrame) -> dict:
    if sub.empty:
        return {"n": 0}
    rng = np.random.default_rng(SEED)
    groups = [g.to_numpy() for _, g in sub.groupby("date").excess]
    means = [np.concatenate([groups[j] for j in rng.integers(0, len(groups), len(groups))]).mean() for _ in range(DRAWS)]
    return {"n": int(len(sub)), "months": len(groups), "excess_mean": float(sub.excess.mean()),
            "excess_median": float(sub.excess.median()),
            "excess_ci95": [float(np.quantile(means, 0.025)), float(np.quantile(means, 0.975))],
            "positive_share": float((sub.excess > 0).mean())}


def summarise(rows: pd.DataFrame, market: str, c: float, regime: pd.Series, judge: bool) -> dict:
    cfg = MARKETS[market]
    side = cfg["side"]
    rows = rows[rows.buyable & rows.r60.notna()].copy()
    rows["signal"] = rows[list(SCALES)].max(axis=1) >= c
    drag = cfg["cost"] + cfg["borrow"] * HOLD / YEAR
    control = rows[~rows.signal].groupby("date")
    sig = rows[rows.signal].copy()
    sig["pnl"] = side * sig.r60 - drag
    sig["excess"] = sig.pnl - side * sig.date.map(control.r60.median())
    sig = sig.dropna(subset=["excess"])
    sig["regime"] = sig.date.map(regime)
    main = block(sig)
    by_regime = {name: block(sig[sig.regime == name]) for name in ("bull", "bear", "range")}
    out = {"c": c, "main": main, "regime": by_regime, "by_year": {y: block(g) for y, g in sig.groupby(sig.date.str[:4])},
           "signals_per_month": sig.groupby("date").size().describe().round(1).to_dict() if len(sig) else {},
           "screened_per_month": rows.groupby("date").size().describe().round(1).to_dict()}
    if len(sig):
        adverse = side * (sig.worst_down if side > 0 else sig.worst_up)
        out["descriptive"] = {
            "pnl_mean": float(sig.pnl.mean()), "pnl_p05": float(sig.pnl.quantile(0.05)), "pnl_min": float(sig.pnl.min()),
            "adverse_median": float(adverse.median()), "adverse_p95_worst": float(adverse.quantile(0.05)),
            "signal_r60_mean": float(sig.r60.mean()), "control_r60_median": float(rows[~rows.signal].r60.median()),
            **{f"excess_hold{h}": float((side * (sig[f"r{h}"] - sig.date.map(control[f"r{h}"].median()))).mean()) - cfg["cost"]
               - cfg["borrow"] * h / YEAR for h in EXTRA_HOLDS},
        }
    if len(sig) and "jump_ahead" in sig:
        out["descriptive"]["without_jump_ahead"] = block(sig[~sig.jump_ahead.astype(bool)])
    if judge:
        live = [v for v in by_regime.values() if v["n"] >= 50]
        checks = {
            "n_ge_200": main["n"] >= 200,
            "excess_ci_above_zero": main["n"] > 0 and main["excess_mean"] > 0 and main["excess_ci95"][0] > 0,
            "positive_share_ge_55": main["n"] > 0 and main["positive_share"] >= 0.55,
            "regimes": sum(v["excess_mean"] > 0 for v in live) >= 2 and all(v["excess_ci95"][1] >= 0 for v in live),
        }
        if side < 0:
            checks["tail_loss_p95_within_40"] = main["n"] > 0 and out["descriptive"]["pnl_p05"] >= -0.40
        out["checks"], out["passed"] = checks, all(checks.values())
    return out


def choose(results: list[dict]) -> dict:
    """开发段选门槛：信号数 ≥ 200 里平均超额最高的；与默认相差不到 0.3 个百分点用默认。"""
    default = next(r for r in results if r["c"] == DEFAULT_C)
    ok = [r for r in results if r["main"]["n"] >= 200]
    if not ok:
        return default
    best = max(ok, key=lambda r: r["main"]["excess_mean"])
    close = default in ok and best["main"]["excess_mean"] - default["main"]["excess_mean"] < TIE
    return default if close else best


def load_cn(dirs: list[Path]):
    names = sorted({p.name for d in dirs for p in d.glob("*.csv")})
    for name in names:
        if not name.startswith(("sh.6", "sz.0", "sz.3")):
            continue
        parts = [pd.read_csv(d / name, dtype={"date": str, "code": str}) for d in dirs if (d / name).exists()]
        parts = [p for p in parts if len(p)]
        if parts:
            yield prepare_cn(pd.concat(parts, ignore_index=True).drop_duplicates("date").sort_values("date"))


def prepare_us(frame: pd.DataFrame, code: str) -> pd.DataFrame | None:
    """新浪美股日线（lppls_stock_screen_fetch 的输出）；复权价从第一个非正数或非有限值起截掉，之前的照用。"""
    f = frame[frame.close > 0].drop_duplicates("date").sort_values("date").reset_index(drop=True)
    bad = ~np.isfinite(f.adj.to_numpy()) | (f.adj.to_numpy() <= 0)
    if bad.any():
        f = f.iloc[:int(bad.argmax())]
    if f.empty:
        return None
    amount = f.amount.where(f.amount > 0, f.close * f.volume)
    has_open = f.open > 0
    return pd.DataFrame({"date": f.date, "code": code, "adj": f.adj, "open_adj": f.open.where(has_open, f.close) * f.adj / f.close,
                         "raw": f.close, "amount": amount, "traded": True, "ok": True, "buyable": has_open})


def load_us(folder: Path):
    """返回 (frames, 剔除数)。"""
    frames, dropped = [], 0
    for path in sorted(folder.glob("*.csv")):
        raw = pd.read_csv(path, dtype={"date": str})
        if len(raw) < MIN_BARS:
            dropped += 1
            continue
        frame = prepare_us(raw, path.stem)
        if frame is None or len(frame) < MIN_BARS:
            dropped += 1
        else:
            frames.append(frame)
    return frames, dropped


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=("fit", "score"))
    parser.add_argument("--market", choices=sorted(MARKETS), required=True)
    parser.add_argument("--segment", choices=sorted(SEGMENTS), required=True)
    parser.add_argument("--stocks", type=Path, nargs="+", required=True)
    parser.add_argument("--index", type=Path, help="行情状态用的指数日线 JSON（dates、close）；A 股默认上证指数")
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--c", type=float)
    parser.add_argument("--procs", type=int, default=os.cpu_count())
    args = parser.parse_args()
    work = args.work / f"{args.market}_{args.segment}"
    work.mkdir(parents=True, exist_ok=True)
    if args.step == "fit":
        from ..features import lppls_scan

        if lppls_scan.SIGN != MARKETS[args.market]["sign"]:
            raise SystemExit(f"{args.market} 须在 LPPLS_SIGN={MARKETS[args.market]['sign']} 下运行")
        if args.market == "hk":
            raise SystemExit("港股的数据源还没有定")
        frames, dropped = (list(load_cn(args.stocks)), 0) if args.market == "cn" else load_us(args.stocks[0])
        dates = pd.Index(sorted({d for f in frames for d in f.date[[0, len(f) - 1]]} | set(max(frames, key=len).date)))
        asofs = month_ends(dates, *SEGMENTS[args.segment])
        table = pd.concat([coarse(f, args.market, asofs) for f in frames], ignore_index=True)
        picked = screened(table, args.market)
        picked.to_csv(work / "screened.csv", index=False)
        codes = set(picked.code)
        series = {f.code.iloc[0]: pd.Series(np.log(f.adj[f.traded].to_numpy()), index=pd.DatetimeIndex(f.date[f.traded]))
                  for f in frames if f.code.iloc[0] in codes}
        jumpy = int(table.jump.sum()) if "jump" in table else 0
        print(json.dumps({"asofs": len(asofs), "fits": len(picked), "stocks": len(frames), "dropped_stocks": dropped,
                          "dropped_jump_rows": jumpy}), flush=True)
        run_fits(picked, series, work / "fits", args.procs)
        return
    dev = args.segment == "dev"
    if not dev and args.c is None:
        parser.error("校准段、测试段必须给出开发段选定的 --c")
    picked = pd.read_csv(work / "screened.csv", dtype={"date": str, "code": str})
    fits = pd.concat([pd.read_csv(p, dtype={"date": str, "code": str}) for p in sorted((work / "fits").glob("fit_*.csv"))])
    rows = picked.merge(fits, on=["date", "code"], how="inner")
    if len(rows) != len(picked):
        raise SystemExit(f"拟合未跑完：{len(rows)} / {len(picked)}")
    if args.index is None and args.market != "cn":
        parser.error("港股、美股评分必须用 --index 给出恒生指数 / 标普 500 的日线")
    index = args.index or Path("web/mock/data/sh000001_bars.json")
    bars = json.loads(index.read_text(encoding="utf-8"))
    regime = regimes(pd.Series(bars["close"], index=bars["dates"], dtype=float))
    result = {"schema": "lppls_stock_screen_v1", "market": args.market, "segment": args.segment,
              "window": [rows.date.min(), rows.date.max()], "screened": int(len(rows)),
              "not_buyable_share": float(1 - rows.buyable.mean())}
    if dev:
        grid = [summarise(rows, args.market, c, regime, False) for c in GRID_C]
        result.update(grid=grid, chosen=choose(grid))
    else:
        result.update(summarise(rows, args.market, args.c, regime, args.segment == "test"))
    (work / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    brief = result["chosen"] if dev else result
    print(json.dumps({k: brief.get(k) for k in ("c", "main", "regime", "passed", "checks")}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
