"""预登记检验 limit_up_rebound_v1：深跌后首个涨停，次日开盘买入之后的走势。

登记见 docs/preregistration_limit_up_rebound.md。只读 baostock 逐股日线目录。
"""

from __future__ import annotations

import argparse
import json
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import numpy as np
import pandas as pd

START, END = "2014-11-01", "2021-07-30"
SEED, DRAWS = 20261129, 2000


def limit_pct(code: str, date: str) -> float:
    symbol = code.split(".")[-1]
    if symbol.startswith("688"):
        return 0.20
    if symbol.startswith(("300", "301")) and date >= "2020-08-24":
        return 0.20
    return 0.10


def limit_price(preclose: float, pct: float) -> float:
    return float(
        (Decimal(str(preclose)) * Decimal(str(1 + pct))).quantize(Decimal("0.01"), ROUND_HALF_UP)
    )


def stock_rows(frame: pd.DataFrame) -> pd.DataFrame:
    """一只股票的事件与对照行；frame 为该股按日期排序的原始日线。"""
    f = frame[(frame.tradestatus == 1) & (frame.volume > 0) & (frame.preclose > 0)].reset_index(
        drop=True
    )
    if len(f) < 272:
        return pd.DataFrame()
    code = f.code.iloc[0]
    adj = (f.close / f.preclose).cumprod().to_numpy()
    scale = adj / f.close.to_numpy()
    open_adj, close = f.open.to_numpy() * scale, adj
    dates = f.date.to_numpy()
    lim = np.array(
        [limit_price(p, limit_pct(code, d)) for p, d in zip(f.preclose, dates, strict=True)]
    )
    is_limit = f.close.to_numpy() >= lim - 1e-9
    open_limit = f.open.to_numpy() >= lim - 1e-9
    high250 = pd.Series(close).rolling(250, min_periods=250).max().shift(1).to_numpy()
    prev_close = np.roll(close, 1)
    drawdown = prev_close / high250 - 1
    recent_limit = (
        pd.Series(is_limit.astype(float)).rolling(60, min_periods=60).sum().shift(1).to_numpy()
    )
    days = pd.to_datetime(dates)
    out = []
    for i in range(251, len(f) - 20):
        if not (START <= dates[i] <= END) or f.isST.iloc[i] == 1 or not drawdown[i] <= -0.5:
            continue
        if (days[i + 20] - days[i]).days > 45:
            continue
        event = bool(is_limit[i] and recent_limit[i] == 0)
        if is_limit[i] and not event:
            continue
        buy = open_adj[i + 1]
        path = close[i + 1 : i + 21] / buy - 1
        out.append(
            {
                "code": code,
                "date": dates[i],
                "event": event,
                "buyable": not open_limit[i + 1],
                "limit_pct": limit_pct(code, dates[i]),
                "drawdown": drawdown[i],
                "r5": close[i + 5] / buy - 1,
                "r20": path[-1],
                "r60": close[i + 60] / buy - 1 if i + 60 < len(f) else np.nan,
                "low20": path.min(),
            }
        )
    return pd.DataFrame(out)


def summarise(rows: pd.DataFrame) -> dict:
    events = rows[rows.event]
    tradable = rows[rows.buyable]
    control = tradable[~tradable.event].groupby("date")[["r5", "r20", "r60"]].median()
    ev = tradable[tradable.event].join(control, on="date", rsuffix="_ctl").dropna(subset=["r20_ctl"])
    ev = ev.assign(x20=ev.r20 - ev.r20_ctl, month=ev.date.str[:7])

    def block(sub: pd.DataFrame) -> dict:
        if sub.empty:
            return {"n": 0}
        rng = np.random.default_rng(SEED)
        groups = [g.x20.to_numpy() for _, g in sub.groupby("month")]
        means = [
            np.concatenate([groups[k] for k in rng.integers(0, len(groups), len(groups))]).mean()
            for _ in range(DRAWS)
        ]
        return {
            "n": int(len(sub)),
            "months": len(groups),
            "r20_mean": float(sub.r20.mean()),
            "r20_median": float(sub.r20.median()),
            "r20_up_share": float((sub.r20 > 0).mean()),
            "control_r20_median": float(sub.r20_ctl.median()),
            "excess20_mean": float(sub.x20.mean()),
            "excess20_median": float(sub.x20.median()),
            "excess20_ci95": [float(np.quantile(means, 0.025)), float(np.quantile(means, 0.975))],
            "excess20_positive_share": float((sub.x20 > 0).mean()),
            "r5_median": float(sub.r5.median()),
            "excess5_median": float((sub.r5 - sub.r5_ctl).median()),
            "r60_median": float(sub.r60.median()),
            "excess60_median": float((sub.r60 - sub.r60_ctl).median()),
            "low20_median": float(sub.low20.median()),
            "stop17_share": float((sub.low20 <= -0.17).mean()),
        }

    main = block(ev)
    passed = (
        main["n"] >= 200
        and main["excess20_mean"] > 0
        and main["excess20_ci95"][0] > 0
        and main["excess20_positive_share"] >= 0.55
    )
    weaker = main["n"] >= 200 and main["excess20_ci95"][1] < 0
    return {
        "schema": "limit_up_rebound_v1",
        "window": [START, END],
        "events_all": int(len(events)),
        "events_unbuyable_share": float(1 - events.buyable.mean()) if len(events) else None,
        "control_stock_days": int((~tradable.event).sum()),
        "main": main,
        "drawdown_60": block(ev[ev.drawdown <= -0.6]),
        "limit_20pct": block(ev[ev.limit_pct == 0.20]),
        "by_year": {y: block(g) for y, g in ev.groupby(ev.date.str[:4])},
        "verdict": "偏强" if passed else "偏弱" if weaker else "没有可分辨的差别",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stocks", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    parts = []
    for path in sorted(args.stocks.glob("*.csv")):
        frame = pd.read_csv(path, dtype={"date": str, "code": str})
        if len(frame):
            parts.append(stock_rows(frame.sort_values("date")))
    result = summarise(pd.concat([p for p in parts if len(p)], ignore_index=True))
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("events_all", "main", "verdict")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
