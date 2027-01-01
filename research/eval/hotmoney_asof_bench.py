"""Point-in-Time (`asof`) 顶级游资龙虎榜交割单时空对撞评测基准。

用于严格在不偷看未来数据的前提下，从两个时点把量化选股引擎与顶级游资真实上榜纯买记录做双盲对撞：
  1. `asof = T-1`（游资 T0 出手前夜收盘）：
     将游资 T0 纯买单拆分为三类生态位——接力连板 (`consec_relay`)、平地首板 (`first_board`)、
     水下/非板分歧吸筹 (`water_dip`)，检验 `T-1` 收盘模型提前捕获率，以及按 `T0 09:25` 开盘先手买入
     相比游资 `T0` 收盘/打板价的日内成本优势 (`t0_open_edge_mean`)。
  2. `asof = T0`（游资 T0 盘后龙虎榜披露后）：
     严格剔除 `T+1` 一字涨停不可买样本 (`open_lim`) 后，对比“无脑全跟游资交割单 (`all_buyable`)”、
     “策略精选放行子集 (`selected`)”与“策略风控拦截子集 (`rejected`)”在 `0.25%` 常规成本及 `0.60%`
     高滑点压力下的胜率、盈亏比、利润因子 (`PF`) 与 `P05` 尾部回撤。
"""

from __future__ import annotations

import math
import re
from typing import Any

import numpy as np
import pandas as pd

FAKE_CAITIAN_RE = re.compile(r"(?:申万宏源|联储证券|东莞证券|财达证券).*彩田路")

TOP_HOTMONEY_SEAT_PATTERNS: dict[str, re.Pattern[str]] = {
    "caitian_core": re.compile(
        r"华泰证券.*深圳彩田路|华泰证券.*长沙湘江中路|中国中金财富.*湖南分公司|(?:国泰海通|国泰君安).*杭州文一西路"
    ),
    "chen_xiaoqun": re.compile(r"中国银河.*大连黄河路|(?:中国银河|国泰海通|申万宏源).*大连金马路"),
    "xiaoxianpai": re.compile(r"(?:国泰君安|国泰海通).*宜昌珍珠路"),
    "jiaoyiyuan": re.compile(r"华泰证券.*天津东丽开发区"),
}

REGIME_ORDER: tuple[str, ...] = ("consec_relay", "first_board", "water_dip")


def _norm_code6(code: Any) -> str:
    raw = str(code or "").strip()
    raw = re.sub(r"^[a-zA-Z]+\.", "", raw)
    raw = re.sub(r"^(?:sh|sz|bj|SH|SZ|BJ)", "", raw)
    return raw.zfill(6)


def identify_hotmoney_clan(seat_name: str) -> str | None:
    """识别营业部是否属于四大顶级游资核心席位（显式排除李鬼申万宏源深圳彩田路等）。"""
    name = str(seat_name or "").strip()
    if not name or FAKE_CAITIAN_RE.search(name):
        return None
    for clan, pat in TOP_HOTMONEY_SEAT_PATTERNS.items():
        if pat.search(name):
            return clan
    return None


def classify_hotmoney_regime(pstreak: float | int | None, is_limit_up: bool) -> str:
    """按 T-1 连板高度与 T0 是否封涨停划分游资买入生态位。"""
    ps = 0.0 if (pstreak is None or not math.isfinite(float(pstreak))) else float(pstreak)
    if ps >= 1.0:
        return "consec_relay"
    if bool(is_limit_up):
        return "first_board"
    return "water_dip"


def summarize_trade_returns(gross_returns: Any, cost: float = 0.0025) -> dict[str, float | int]:
    """统计扣费后单笔收益向量的样本数、胜率、盈亏比、利润因子、均值、中位数与 P05 尾亏。"""
    if cost < 0 or not math.isfinite(cost):
        raise ValueError(f"cost must be finite and non-negative, got {cost!r}")
    arr = np.asarray(gross_returns, dtype=float)
    arr = arr[np.isfinite(arr)] - float(cost)
    n = int(len(arr))
    if n == 0:
        return {
            "n": 0,
            "win_rate": float("nan"),
            "pl_ratio": float("nan"),
            "pf": float("nan"),
            "mean_net": float("nan"),
            "median_net": float("nan"),
            "p05_net": float("nan"),
        }
    wins = arr[arr > 0.0]
    losses = arr[arr <= 0.0]
    win_rate = float(len(wins) / n)
    loss_abs_sum = float(np.abs(losses).sum())
    loss_abs_mean = float(np.abs(losses).mean()) if len(losses) > 0 else 0.0
    if len(wins) == 0:
        pl_ratio = 0.0
        pf = 0.0
    elif loss_abs_sum <= 0.0:
        pl_ratio = float("inf")
        pf = float("inf")
    else:
        pl_ratio = float(wins.mean() / loss_abs_mean)
        pf = float(wins.sum() / loss_abs_sum)
    return {
        "n": n,
        "win_rate": win_rate,
        "pl_ratio": pl_ratio,
        "pf": pf,
        "mean_net": float(arr.mean()),
        "median_net": float(np.median(arr)),
        "p05_net": float(np.quantile(arr, 0.05)),
    }


def evaluate_t_minus_1_precapture(
    hotmoney_trades: pd.DataFrame,
    prev_trading_day: dict[str, str],
    signal_sets: dict[str, set[tuple[str, str]]],
) -> dict[str, Any]:
    """回拨至 `asof = T-1` 收盘，评测各选股池对游资 T0 实盘出手的提前捕获率与 T0 开盘先手价差优势。

    参数:
        hotmoney_trades: 必含 `date`, `code`, `pstreak`, `lim` 列；可选 `open_t0`, `close_t0`, `lastlim`。
        prev_trading_day: `T0 -> T-1` 严格前推一交易日映射；若发现 `T-1 >= T0` 直接抛错阻断未来泄漏。
        signal_sets: `{策略名: {(asof_date, code6), ...}}` 信号集合（`code` 自动统一为 6 位数字代码）。
    """
    required = {"date", "code", "pstreak", "lim"}
    missing = required - set(hotmoney_trades.columns)
    if missing:
        raise ValueError(f"hotmoney_trades missing required columns: {sorted(missing)}")

    for t0_dt, prev_dt in prev_trading_day.items():
        if prev_dt >= t0_dt:
            raise ValueError(f"Lookahead violation in prev_trading_day: {t0_dt!r} -> {prev_dt!r}")

    norm_signals: dict[str, set[tuple[str, str]]] = {
        name: {(str(dt), _norm_code6(c)) for dt, c in pairs}
        for name, pairs in signal_sets.items()
    }

    df = hotmoney_trades.copy()
    df["date_s"] = df["date"].astype(str)
    df["code6"] = df["code"].map(_norm_code6)
    df["prev_date"] = df["date_s"].map(prev_trading_day)
    bad_lookahead = df[df["prev_date"].notna() & (df["prev_date"] >= df["date_s"])]
    if not bad_lookahead.empty:
        raise ValueError("Lookahead violation: mapped prev_date >= trade date")

    df["regime"] = [
        classify_hotmoney_regime(ps, bool(lim))
        for ps, lim in zip(df["pstreak"], df["lim"], strict=False)
    ]
    if "open_t0" in df.columns and "close_t0" in df.columns:
        o_px = pd.to_numeric(df["open_t0"], errors="coerce")
        c_px = pd.to_numeric(df["close_t0"], errors="coerce")
        df["t0_open_edge"] = np.where((o_px > 0) & (c_px > 0), c_px / o_px - 1.0, np.nan)
    else:
        df["t0_open_edge"] = np.nan

    n_total = int(len(df))
    regimes_out: dict[str, dict[str, Any]] = {}
    for reg in REGIME_ORDER:
        sub = df[df["regime"] == reg]
        n_reg = int(len(sub))
        reg_entry: dict[str, Any] = {
            "n": n_reg,
            "share": float(n_reg / n_total) if n_total > 0 else float("nan"),
            "signals": {},
        }
        if reg == "water_dip" and "lastlim" in sub.columns and n_reg > 0:
            ll = pd.to_numeric(sub["lastlim"], errors="coerce").fillna(999.0)
            reg_entry["memory_dragon_10d_share"] = float((ll <= 10.0).mean())
        for sig_name, sig_pairs in norm_signals.items():
            hits = [
                bool(pd.notna(p_dt) and (str(p_dt), c6) in sig_pairs)
                for p_dt, c6 in zip(sub["prev_date"], sub["code6"], strict=False)
            ]
            hit_arr = np.asarray(hits, dtype=bool)
            n_hit = int(hit_arr.sum())
            edges = sub.loc[hit_arr, "t0_open_edge"].to_numpy(dtype=float) if n_hit > 0 else np.array([])
            edges = edges[np.isfinite(edges)]
            reg_entry["signals"][sig_name] = {
                "n_hit": n_hit,
                "hit_rate": float(n_hit / n_reg) if n_reg > 0 else float("nan"),
                "t0_open_edge_mean": float(edges.mean()) if len(edges) > 0 else float("nan"),
            }
        regimes_out[reg] = reg_entry

    return {
        "n_total": n_total,
        "regimes": regimes_out,
    }


def evaluate_t0_post_lhb_selection(
    hotmoney_trades: pd.DataFrame,
    selected_mask: Any,
    ret_col: str = "gross_ret",
    open_lim_col: str = "open_lim",
    cost_std: float = 0.0025,
    cost_stress: float = 0.0060,
) -> dict[str, Any]:
    """在 `asof = T0` 盘后视角下对比“无脑跟游资交割单”与“策略风控过滤后精选集”的净收益与尾亏剪刀差。"""
    if ret_col not in hotmoney_trades.columns:
        raise ValueError(f"hotmoney_trades missing return column {ret_col!r}")
    mask_arr = np.asarray(selected_mask, dtype=bool)
    if len(mask_arr) != len(hotmoney_trades):
        raise ValueError(
            f"selected_mask length {len(mask_arr)} does not match hotmoney_trades length {len(hotmoney_trades)}"
        )

    df = hotmoney_trades.copy()
    df["_sel"] = mask_arr
    if open_lim_col in df.columns:
        unbuyable = df[open_lim_col].fillna(False).astype(bool)
        n_open_lim_excluded = int(unbuyable.sum())
        buyable = df[~unbuyable].copy()
    else:
        n_open_lim_excluded = 0
        buyable = df

    buyable = buyable[pd.to_numeric(buyable[ret_col], errors="coerce").notna()].copy()
    rets_all = buyable[ret_col].to_numpy(dtype=float)
    rets_sel = buyable.loc[buyable["_sel"], ret_col].to_numpy(dtype=float)
    rets_rej = buyable.loc[~buyable["_sel"], ret_col].to_numpy(dtype=float)

    std_all = summarize_trade_returns(rets_all, cost=cost_std)
    std_sel = summarize_trade_returns(rets_sel, cost=cost_std)
    std_rej = summarize_trade_returns(rets_rej, cost=cost_std)

    stress_all = summarize_trade_returns(rets_all, cost=cost_stress)
    stress_sel = summarize_trade_returns(rets_sel, cost=cost_stress)
    stress_rej = summarize_trade_returns(rets_rej, cost=cost_stress)

    return {
        "n_raw": int(len(hotmoney_trades)),
        "n_open_lim_excluded": n_open_lim_excluded,
        "n_buyable": int(len(buyable)),
        "cost_std": {
            "cost": cost_std,
            "all_buyable": std_all,
            "selected": std_sel,
            "rejected": std_rej,
            "mean_lift": float(std_sel["mean_net"] - std_all["mean_net"])
            if (std_sel["n"] > 0 and std_all["n"] > 0)
            else float("nan"),
            "p05_tail_improvement": float(std_sel["p05_net"] - std_all["p05_net"])
            if (std_sel["n"] > 0 and std_all["n"] > 0)
            else float("nan"),
        },
        "cost_stress": {
            "cost": cost_stress,
            "all_buyable": stress_all,
            "selected": stress_sel,
            "rejected": stress_rej,
        },
    }
