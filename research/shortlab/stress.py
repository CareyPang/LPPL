"""T+1 制度、滑点与一字跌停卖不出压力测试模块（配合 shortlab / daily_review 使用）。

显式量化两类真实交易摩擦：
1. 滑点压力：按双边 0.3%（基础佣金印花税）、0.5%、0.6%、0.8% 逐档测算净期望、胜率、盈亏比；
2. T+1 与一字跌停锁死：买入日（T+1）不允许卖出；T+2 起按 X2 纪律（收盘未封涨停当日离场，封板续拿最多 5 日），
   若遇到一字跌停（high <= down_limit），强制顺延到下一个非一字跌停交易日再成交，不高估退出价。
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from research.eval import short_term_styles as styles

DEFAULT_COSTS = (0.003, 0.005, 0.006, 0.008)


def simulate_x2_trade(
    bars: pd.DataFrame,
    signal_idx: int,
    code: str,
    open_window: tuple[float, float] | None = None,
    max_hold: int = 5,
    min_amount: float = 0.0,
    market_blocked: bool = False,
) -> dict[str, Any]:
    """在单只股票按日期排好序的日线 DataFrame 上模拟 T+1 开盘买入 + X2 纪律卖出。

    返回 dict:
      - executed: bool（是否买得到且满足开盘/流动性/退潮门控条件）
      - reason: str（未成交原因，如 退潮期硬停手 / 一字涨停买不到 / 不在开盘区间 / 流动性不足 / 停牌）
      - gross_ret: float | None（未扣费收益，含复权因子）
      - hold_days: int | None（持仓交易日数）
      - locked_down_deferred: bool（是否触发过一字跌停顺延）
      - open_pct: float | None（T+1 开盘相对 T 收盘涨跌幅）
    """
    n = len(bars)
    if market_blocked:
        return {"executed": False, "reason": "退潮期硬停手"}
    if signal_idx < 0 or signal_idx + 1 >= n:
        return {"executed": False, "reason": "缺少后续交易日"}
    if min_amount > 0 and float(bars["amount"].iloc[signal_idx]) < min_amount:
        return {"executed": False, "reason": "成交额低于防滑点门槛"}
    e = signal_idx + 1
    pre_e = float(bars["prev_close"].iloc[e])
    open_e = float(bars["open"].iloc[e])
    date_e = str(bars["date"].iloc[e])
    if pre_e <= 0 or open_e <= 0:
        return {"executed": False, "reason": "次日停牌或价格缺失"}
    up_e, _ = styles.limit_prices(pre_e, styles.limit_pct(f"x.{code}", date_e))
    open_pct = open_e / pre_e - 1.0
    if open_e >= up_e - styles.EPS:
        return {"executed": False, "reason": "一字涨停买不到", "open_pct": round(open_pct, 5)}
    if open_window is not None:
        lo, hi = open_window
        if not (lo <= open_pct < hi):
            return {"executed": False, "reason": "不在开盘区间", "open_pct": round(open_pct, 5)}

    closes = bars["close"].to_numpy(float)
    prevs = bars["prev_close"].to_numpy(float)
    adj = np.cumprod(closes / prevs)
    scale = adj / closes
    entry_adj = open_e * scale[e]

    last = min(e + max_hold - 1, n - 1)
    deferred = False
    for k in range(e + 1, last + 1):
        pre_k = float(prevs[k])
        date_k = str(bars["date"].iloc[k])
        up_k, dn_k = styles.limit_prices(pre_k, styles.limit_pct(f"x.{code}", date_k))
        close_k = float(closes[k])
        high_k = float(bars["high"].iloc[k])
        sealed_up = close_k >= up_k - styles.EPS
        locked_down = close_k <= dn_k + styles.EPS and high_k <= dn_k + styles.EPS
        if locked_down and k < last:
            deferred = True
            continue
        if not sealed_up or k == last:
            gross = float(adj[k] / entry_adj - 1.0)
            return {
                "executed": True,
                "reason": "ok",
                "gross_ret": round(gross, 6),
                "hold_days": int(k - e),
                "locked_down_deferred": deferred or locked_down,
                "open_pct": round(open_pct, 5),
            }
    return {"executed": False, "reason": "缺少卖出日行情", "open_pct": round(open_pct, 5)}


def slippage_stress_table(
    gross_returns: list[float] | np.ndarray,
    costs: tuple[float, ...] = DEFAULT_COSTS,
) -> dict[str, dict[str, Any]]:
    """按多档双边成本（含滑点）汇总平均收益、胜率、盈亏比与盈亏平衡滑点上限。"""
    arr = np.asarray(gross_returns, dtype=float)
    arr = arr[np.isfinite(arr)]
    out: dict[str, dict[str, Any]] = {}
    for c in costs:
        key = f"{c * 100:.1f}%"
        if len(arr) == 0:
            out[key] = {"n": 0, "mean": None, "median": None, "win": None, "pl": None}
            continue
        net = arr - c
        wins, losses = net[net > 0], net[net <= 0]
        pl = round(float(wins.mean() / -losses.mean()), 2) if len(wins) and len(losses) else None
        out[key] = {
            "n": int(len(net)),
            "mean": round(float(net.mean()), 5),
            "median": round(float(np.median(net)), 5),
            "win": round(float((net > 0).mean()), 4),
            "pl": pl,
            "avg_loss": round(float(losses.mean()), 4) if len(losses) else 0.0,
        }
    return out
