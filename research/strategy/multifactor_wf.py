"""Walk-Forward Multi-Factor Strategy Engine (Stage 3B).

Implements a strictly Point-in-Time (PIT), zero-lookahead, T+1 + 0.3% round-trip cost
Walk-Forward quantitative research engine aligned with the Two-Layer Linkage paradigm:
  - Mid-term Layer (1-12 months): market regime filter, bubble acceleration / exhaustion
    proxy, drawdown depth & slow-bleed vs panic speed classifier, optional PIT valuation
    and market breadth context.
  - Short-term Layer (5-20 days): 10/20/60d price-level structure, MA20/60/120 dynamics,
    causal Chan stroke/centre structure (ZG/ZD/buy3/sell3), volume contraction/expansion,
    and Omori big-down-day cooling + MA20 reclaim checks.

Three High-Conviction Resonance Strategies (each benchmarked against single-factor
baselines and buy-and-hold via expanding/rolling Walk-Forward validation):
  1. Top Risk / Escape Defense (逃顶风控)
  2. Bottom / Dip Resonance (抄底观察) — multi-asset OHLCV & individual-stock dip panel
  3. Short-Term Swing Resonance (短线波段 5-20d)

Design invariants:
  - Zero lookahead: truncating input series (and external context) at day t yields
    bit-identical features and signals at day t.
  - Strict T+1 execution: signals on bar t close execute at bar t+1 open; positions
    cannot be sold on entry day t+1.
  - Strict Walk-Forward isolation: for OOS test year Y, parameter selection uses ONLY
    training trades/events whose full exit / outcome date <= (Y-1)-12-31.
  - Local-only data: zero network calls, zero dependency on exchange_calendars.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from research.features.chan_structure import chan

DEFAULT_ROUND_TRIP_COST = 0.003  # 0.30% round-trip (0.15% entry + 0.15% exit)
DEFAULT_TRADING_DAYS_PER_YEAR = 252


# ---------------------------------------------------------------------------
# Data containers & configurations
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AssetData:
    """Normalized OHLCV container for a single index or stock."""

    symbol: str
    ohlcv: pd.DataFrame
    limit_pct: float | None = None


@dataclass(frozen=True)
class TradeConfig:
    """Execution parameters for strict T+1 long trade simulation."""

    max_hold: int = 20
    round_trip_cost: float = DEFAULT_ROUND_TRIP_COST
    stop_atr_mult: float | None = 2.0
    use_struct_stop: bool = True
    tp_atr_mult: float | None = 2.5
    tp_fraction: float = 0.5
    trail_breakeven_after_tp: bool = True
    cooldown_bars: int = 0
    limit_pct: float | None = None
    max_open_gap: float | None = None


@dataclass
class WalkForwardResult:
    """Aggregated out-of-sample Walk-Forward evaluation bundle."""

    strategy_name: str
    mode: str
    oos_metrics: dict[str, Any]
    year_by_year: dict[str, dict[str, Any]]
    per_asset: dict[str, dict[str, Any]]
    selected_params_by_year: dict[str, dict[str, Any]]
    trades: pd.DataFrame
    daily_equity: pd.DataFrame
    event_summary: dict[str, Any] = field(default_factory=dict)
    latest_recommended_params: dict[str, Any] = field(default_factory=dict)
    horizon_events: pd.DataFrame = field(default_factory=pd.DataFrame)


# ---------------------------------------------------------------------------
# Small, pre-defined, economically grounded parameter grids
# ---------------------------------------------------------------------------

TOP_BASELINE_DIST_GRID: list[dict[str, Any]] = [
    {"dist_th": d, "cooldown": 15, "reentry_mode": "ma20"}
    for d in (0.20, 0.25, 0.30, 0.35)
]

TOP_BASELINE_VOL_GRID: list[dict[str, Any]] = [
    {"vol_th": v, "cooldown": 15, "reentry_mode": "ma20"}
    for v in (1.35, 1.45, 1.55, 1.65)
]

TOP_OHLCV_GRID: list[dict[str, Any]] = [
    {
        "dist_th": dist_th,
        "runup_th": runup_th,
        "break_mode": break_mode,
        "arm_window": 25,
        "cooldown": 15,
        "reentry_mode": "ma20_cool",
    }
    for dist_th in (0.20, 0.25, 0.30)
    for runup_th in (0.45, 0.60)
    for break_mode in ("ma20_slope", "ma20_or_l10")
]

TOP_RESONANCE_GRID: list[dict[str, Any]] = [
    {
        "dist_th": dist_th,
        "runup_th": 0.45,
        "erp_max": erp_max,
        "break_mode": break_mode,
        "arm_window": 25,
        "cooldown": 15,
        "reentry_mode": "ma20_cool",
    }
    for dist_th in (0.15, 0.20, 0.25)
    for erp_max in (0.25, 0.35)
    for break_mode in ("ma20", "ma20_slope")
]

BOTTOM_BASELINE_DD_GRID: list[dict[str, Any]] = [
    {"dd_th": dd_th, "max_hold": 60, "stop_atr": None, "tp_atr": None}
    for dd_th in (-0.18, -0.22, -0.28)
]

BOTTOM_BASELINE_MA20_GRID: list[dict[str, Any]] = [
    {"dd_th": dd_th, "max_hold": 60, "stop_atr": None, "tp_atr": None}
    for dd_th in (-0.15, -0.20, -0.25)
]

BOTTOM_OHLCV_GRID: list[dict[str, Any]] = [
    {
        "dd_th": dd_th,
        "mkt_dd_th": mkt_dd_th,
        "min_days_peak": 25,
        "stop_atr": stop_atr,
        "tp_atr": 4.0,
        "max_hold": 60,
    }
    for dd_th in (-0.18, -0.22, -0.28)
    for mkt_dd_th in (-0.10, -0.15)
    for stop_atr in (3.0, 4.0)
]

BOTTOM_RESONANCE_GRID: list[dict[str, Any]] = [
    {
        "dd_th": dd_th,
        "val_th": val_th,
        "min_days_peak": 20,
        "stop_atr": stop_atr,
        "tp_atr": 4.0,
        "max_hold": 60,
        "require_ma20_flat": True,
    }
    for dd_th in (-0.15, -0.20, -0.25)
    for val_th in (0.60, 0.70)
    for stop_atr in (3.0, 4.0)
]

DIP_PANEL_RESONANCE_GRID: list[dict[str, Any]] = [
    {
        "val_th": val_th,
        "mkt_dd_max": mkt_dd_max,
        "require_mkt_cool": req_cool,
        "max_rv20": max_rv,
    }
    for val_th in (0.60, 0.70, 0.75)
    for mkt_dd_max in (-0.10, -0.18)
    for req_cool in (False, True)
    for max_rv in (0.65, 0.90)
]

SWING_PULLBACK_GRID: list[dict[str, Any]] = [
    {
        "vol_max": vol_max,
        "stop_atr": stop_atr,
        "tp_atr": 3.5,
        "max_hold": hold,
        "pull_band_atr": 0.75,
    }
    for vol_max in (0.95, 1.10)
    for stop_atr in (2.5, 3.5)
    for hold in (10, 15, 20)
]

SWING_BREAKOUT_GRID: list[dict[str, Any]] = [
    {
        "dist_max": dist_max,
        "vol_min": vol_min,
        "stop_atr": stop_atr,
        "tp_atr": 3.5,
        "max_hold": hold,
    }
    for dist_max in (0.06, 0.09)
    for vol_min in (1.00, 1.15)
    for stop_atr in (3.0,)
    for hold in (10, 15, 20)
]

SWING_CHAN_GRID: list[dict[str, Any]] = [
    {
        "dist_max": dist_max,
        "vol_min": vol_min,
        "stop_atr": 3.0,
        "tp_atr": 3.5,
        "max_hold": hold,
        "chan_mode": chan_mode,
    }
    for dist_max in (0.06, 0.09)
    for vol_min in (1.00, 1.15)
    for hold in (15, 20)
    for chan_mode in ("above_zg", "not_below_zd")
]


# ---------------------------------------------------------------------------
# Local-only data loading & strict PIT alignment
# ---------------------------------------------------------------------------


def normalize_ohlcv(frame: pd.DataFrame) -> pd.DataFrame:
    """Validate and sort an OHLCV DataFrame with ISO YYYY-MM-DD date strings."""
    required = {"date", "open", "high", "low", "close"}
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"OHLCV frame missing required columns: {sorted(missing)}")

    df = frame.copy()
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    df = df.sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)
    for col in ("open", "high", "low", "close"):
        df[col] = pd.to_numeric(df[col], errors="coerce").astype(float)
    valid = (
        np.isfinite(df["open"])
        & np.isfinite(df["high"])
        & np.isfinite(df["low"])
        & np.isfinite(df["close"])
        & (df["open"] > 0)
        & (df["high"] > 0)
        & (df["low"] > 0)
        & (df["close"] > 0)
        & (df["high"] >= df["low"])
    )
    df = df.loc[valid].reset_index(drop=True)
    if "volume" in df.columns:
        df["volume"] = pd.to_numeric(df["volume"], errors="coerce").astype(float)
    else:
        df["volume"] = np.nan
    if "amount" in df.columns:
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce").astype(float)
    else:
        df["amount"] = np.nan
    return df


def load_ohlcv_parquet(path: Path | str) -> pd.DataFrame:
    """Load and normalize a local frozen parquet OHLCV file."""
    return normalize_ohlcv(pd.read_parquet(Path(path)))


def load_valuation_pit(path: Path | str) -> pd.DataFrame:
    """Load strictly PIT historical valuation series (erp_pct, pbn_pct)."""
    df = pd.read_csv(Path(path))
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    df = df.sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)
    for col in ("erp", "erp_pct", "pbn_ratio", "pbn_pct"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").astype(float)
    return df


def load_breadth_pit(market_dir: Path | str) -> pd.DataFrame:
    """Combine local historical breadth CSVs chronologically without lookahead."""
    base = Path(market_dir)
    parts: list[pd.DataFrame] = []
    for fname in ("breadth_state_2013_2021_baostock.csv", "breadth_state_seed.csv"):
        p = base / fname
        if p.exists():
            sub = pd.read_csv(p)
            sub["date"] = pd.to_datetime(sub["date"]).dt.strftime("%Y-%m-%d")
            parts.append(sub)
    if not parts:
        return pd.DataFrame(columns=["date", "red", "lu", "ld", "amount_yi", "P20"])
    merged = pd.concat(parts, ignore_index=True)
    merged = merged.sort_values("date").drop_duplicates("date", keep="first").reset_index(drop=True)
    for col in ("red", "lu", "ld", "amount_yi", "P20"):
        if col in merged.columns:
            merged[col] = pd.to_numeric(merged[col], errors="coerce").astype(float)
    return merged


def align_context_pit(
    dates: pd.Series | np.ndarray,
    context_df: pd.DataFrame,
    columns: list[str],
    *,
    lag_days: int = 0,
    max_stale_rows: int | None = None,
) -> dict[str, np.ndarray]:
    """Strictly causal PIT alignment via searchsorted.

    For each date d in ``dates``, picks the latest row in ``context_df`` with:
      - ``ctx_date <= d`` when ``lag_days == 0``
      - ``ctx_date < d`` when ``lag_days >= 1`` (for T+1 disclosed series)
    Truncating ``context_df`` at ``<= d`` yields bit-identical output at date ``d``.
    """
    target_dates = np.asarray(dates, dtype="U10")
    n = len(target_dates)
    if context_df is None or context_df.empty:
        return {col: np.full(n, np.nan, dtype=float) for col in columns}

    ctx = context_df.copy()
    ctx["date"] = pd.to_datetime(ctx["date"]).dt.strftime("%Y-%m-%d")
    ctx = ctx.sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)
    ctx_dates = ctx["date"].to_numpy(dtype="U10")

    side = "right" if lag_days == 0 else "left"
    pos = np.searchsorted(ctx_dates, target_dates, side=side) - 1
    if lag_days > 1:
        pos = pos - (lag_days - 1)

    valid = pos >= 0
    if max_stale_rows is not None and n > 0:
        # Optional staleness guard based on calendar-day distance
        td_target = pd.to_datetime(target_dates)
        safe_pos = np.maximum(pos, 0)
        td_ctx = pd.to_datetime(ctx_dates[safe_pos])
        age_days = (td_target - td_ctx).days.to_numpy()
        valid = valid & (age_days <= max_stale_rows)

    safe_pos = np.maximum(pos, 0)
    out: dict[str, np.ndarray] = {}
    for col in columns:
        if col not in ctx.columns:
            out[col] = np.full(n, np.nan, dtype=float)
            continue
        vals = ctx[col].to_numpy()
        if np.issubdtype(vals.dtype, np.number) or vals.dtype == np.bool_:
            arr = vals.astype(float, copy=False)
            out[col] = np.where(valid, arr[safe_pos], np.nan)
        else:
            out[col] = np.where(valid, vals[safe_pos], None)
    return out


# ---------------------------------------------------------------------------
# Strictly causal mathematical primitives (bit-identical under truncation)
# ---------------------------------------------------------------------------


def _quad_convexity_weights(window: int) -> np.ndarray:
    """Exact OLS weights for quadratic term a in y ~ a*u^2 + b*u + c, u in [0, 1]."""
    u = np.linspace(0.0, 1.0, window, dtype=np.float64)
    design = np.column_stack([u * u, u, np.ones(window, dtype=np.float64)])
    return np.linalg.pinv(design)[0].astype(np.float64)


def _causal_log_convexity(log_close: np.ndarray, window: int) -> np.ndarray:
    """Bit-identical causal quadratic curvature over trailing ``window`` bars."""
    n = len(log_close)
    out = np.full(n, np.nan, dtype=np.float64)
    if n < window:
        return out
    w = _quad_convexity_weights(window)
    win = np.lib.stride_tricks.sliding_window_view(log_close, window)
    ok = np.isfinite(win).all(axis=1)
    if ok.any():
        # Row-wise product + axis=1 sum is independent of outer array length n (bit-identical under truncation).
        out[window - 1 :][ok] = np.sum(win[ok] * w[None, :], axis=1)
    return out


def _causal_rolling_pct_rank(values: np.ndarray, window: int, min_periods: int) -> np.ndarray:
    """Bit-identical causal rolling empirical CDF P(x_past <= x_t) over trailing window."""
    n = len(values)
    out = np.full(n, np.nan, dtype=np.float64)
    prefix_end = min(n, window - 1)
    for t in range(prefix_end):
        v = values[t]
        if not np.isfinite(v):
            continue
        seg = values[: t + 1]
        finite = seg[np.isfinite(seg)]
        if len(finite) >= min_periods:
            out[t] = float(np.mean(finite <= v))
    if n >= window:
        win = np.lib.stride_tricks.sliding_window_view(values, window)
        finite_mask = np.isfinite(win)
        cur = win[:, -1]
        cur_ok = np.isfinite(cur)
        all_fin = finite_mask.all(axis=1) & cur_ok
        tail = out[window - 1 :]
        if all_fin.any():
            tail[all_fin] = np.mean(win[all_fin] <= cur[all_fin, None], axis=1)
        partial = (~all_fin) & cur_ok & (finite_mask.sum(axis=1) >= min_periods)
        for idx in np.flatnonzero(partial):
            row = win[idx]
            fin = row[finite_mask[idx]]
            tail[idx] = float(np.mean(fin <= cur[idx]))
    return out


def _causal_rolling_quantile(
    values: np.ndarray,
    window: int,
    min_periods: int,
    q: float,
) -> np.ndarray:
    """Bit-identical causal rolling quantile over trailing window."""
    n = len(values)
    out = np.full(n, np.nan, dtype=np.float64)
    prefix_end = min(n, window - 1)
    for t in range(prefix_end):
        seg = values[: t + 1]
        finite = seg[np.isfinite(seg)]
        if len(finite) >= min_periods:
            out[t] = float(np.quantile(finite, q))
    if n >= window:
        win = np.lib.stride_tricks.sliding_window_view(values, window)
        finite_mask = np.isfinite(win)
        all_fin = finite_mask.all(axis=1)
        tail = out[window - 1 :]
        if all_fin.any():
            tail[all_fin] = np.quantile(win[all_fin], q, axis=1)
        partial = (~all_fin) & (finite_mask.sum(axis=1) >= min_periods)
        for idx in np.flatnonzero(partial):
            tail[idx] = float(np.quantile(win[idx][finite_mask[idx]], q))
    return out


def _causal_rolling_peak_stats(
    close: np.ndarray,
    window: int,
    min_periods: int = 60,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (rolling_high, drawdown, days_since_peak) strictly causally."""
    n = len(close)
    hi = np.full(n, np.nan, dtype=np.float64)
    dd = np.full(n, np.nan, dtype=np.float64)
    age = np.full(n, np.nan, dtype=np.float64)
    prefix_end = min(n, window - 1)
    for t in range(prefix_end):
        seg = close[: t + 1]
        if len(seg) < min_periods:
            continue
        max_val = float(np.max(seg))
        peak_offset = int(np.where(seg == max_val)[0][-1])
        hi[t] = max_val
        dd[t] = close[t] / max_val - 1.0 if max_val > 0 else np.nan
        age[t] = float((len(seg) - 1) - peak_offset)
    if n >= window:
        win = np.lib.stride_tricks.sliding_window_view(close, window)
        rev = win[:, ::-1]
        # argmax on reversed row gives distance from current bar to the latest peak!
        age_tail = np.argmax(rev, axis=1).astype(np.float64)
        hi_tail = rev[np.arange(len(rev)), age_tail.astype(int)]
        cur_tail = close[window - 1 :]
        hi[window - 1 :] = hi_tail
        dd[window - 1 :] = _safe_div(cur_tail, hi_tail) - 1.0
        age[window - 1 :] = age_tail
    return hi, dd, age


def _causal_rolling_mean(values: np.ndarray, window: int, min_periods: int | None = None) -> np.ndarray:
    """Bit-identical causal rolling mean (row-wise axis=1 reduction avoids sliding sum drift)."""
    n = len(values)
    mp = window if min_periods is None else min_periods
    out = np.full(n, np.nan, dtype=np.float64)
    prefix_end = min(n, window - 1)
    for t in range(prefix_end):
        seg = values[: t + 1]
        finite = seg[np.isfinite(seg)]
        if len(finite) >= mp:
            out[t] = float(np.mean(finite))
    if n >= window:
        win = np.lib.stride_tricks.sliding_window_view(values, window)
        finite_mask = np.isfinite(win)
        all_fin = finite_mask.all(axis=1)
        tail = out[window - 1 :]
        if all_fin.any():
            tail[all_fin] = np.mean(win[all_fin], axis=1)
        partial = (~all_fin) & (finite_mask.sum(axis=1) >= mp)
        for idx in np.flatnonzero(partial):
            tail[idx] = float(np.mean(win[idx][finite_mask[idx]]))
    return out


def _causal_rolling_std(values: np.ndarray, window: int, min_periods: int | None = None) -> np.ndarray:
    """Bit-identical causal sample std (ddof=1)."""
    n = len(values)
    mp = window if min_periods is None else min_periods
    out = np.full(n, np.nan, dtype=np.float64)
    prefix_end = min(n, window - 1)
    for t in range(prefix_end):
        seg = values[: t + 1]
        finite = seg[np.isfinite(seg)]
        if len(finite) >= mp and len(finite) >= 2:
            out[t] = float(np.std(finite, ddof=1))
    if n >= window:
        win = np.lib.stride_tricks.sliding_window_view(values, window)
        finite_mask = np.isfinite(win)
        all_fin = finite_mask.all(axis=1)
        tail = out[window - 1 :]
        if all_fin.any() and window >= 2:
            tail[all_fin] = np.std(win[all_fin], axis=1, ddof=1)
        partial = (~all_fin) & (finite_mask.sum(axis=1) >= max(mp, 2))
        for idx in np.flatnonzero(partial):
            tail[idx] = float(np.std(win[idx][finite_mask[idx]], ddof=1))
    return out


def _causal_rolling_max(values: np.ndarray, window: int, min_periods: int | None = None) -> np.ndarray:
    """Bit-identical causal rolling maximum."""
    n = len(values)
    mp = window if min_periods is None else min_periods
    out = np.full(n, np.nan, dtype=np.float64)
    prefix_end = min(n, window - 1)
    for t in range(prefix_end):
        seg = values[: t + 1]
        finite = seg[np.isfinite(seg)]
        if len(finite) >= mp:
            out[t] = float(np.max(finite))
    if n >= window:
        win = np.lib.stride_tricks.sliding_window_view(values, window)
        finite_mask = np.isfinite(win)
        all_fin = finite_mask.all(axis=1)
        tail = out[window - 1 :]
        if all_fin.any():
            tail[all_fin] = np.max(win[all_fin], axis=1)
        partial = (~all_fin) & (finite_mask.sum(axis=1) >= mp)
        for idx in np.flatnonzero(partial):
            tail[idx] = float(np.max(win[idx][finite_mask[idx]]))
    return out


def _causal_rolling_min(values: np.ndarray, window: int, min_periods: int | None = None) -> np.ndarray:
    """Bit-identical causal rolling minimum."""
    n = len(values)
    mp = window if min_periods is None else min_periods
    out = np.full(n, np.nan, dtype=np.float64)
    prefix_end = min(n, window - 1)
    for t in range(prefix_end):
        seg = values[: t + 1]
        finite = seg[np.isfinite(seg)]
        if len(finite) >= mp:
            out[t] = float(np.min(finite))
    if n >= window:
        win = np.lib.stride_tricks.sliding_window_view(values, window)
        finite_mask = np.isfinite(win)
        all_fin = finite_mask.all(axis=1)
        tail = out[window - 1 :]
        if all_fin.any():
            tail[all_fin] = np.min(win[all_fin], axis=1)
        partial = (~all_fin) & (finite_mask.sum(axis=1) >= mp)
        for idx in np.flatnonzero(partial):
            tail[idx] = float(np.min(win[idx][finite_mask[idx]]))
    return out


def _causal_rolling_sum(values: np.ndarray, window: int, min_periods: int | None = None) -> np.ndarray:
    """Bit-identical causal rolling sum."""
    n = len(values)
    mp = window if min_periods is None else min_periods
    out = np.full(n, np.nan, dtype=np.float64)
    prefix_end = min(n, window - 1)
    for t in range(prefix_end):
        seg = values[: t + 1]
        finite = seg[np.isfinite(seg)]
        if len(finite) >= mp:
            out[t] = float(np.sum(finite))
    if n >= window:
        win = np.lib.stride_tricks.sliding_window_view(values, window)
        finite_mask = np.isfinite(win)
        all_fin = finite_mask.all(axis=1)
        tail = out[window - 1 :]
        if all_fin.any():
            tail[all_fin] = np.sum(win[all_fin], axis=1)
        partial = (~all_fin) & (finite_mask.sum(axis=1) >= mp)
        for idx in np.flatnonzero(partial):
            tail[idx] = float(np.sum(win[idx][finite_mask[idx]]))
    return out


def _shift_arr(arr: np.ndarray, periods: int = 1, fill: float = np.nan) -> np.ndarray:
    out = np.full(len(arr), fill, dtype=np.float64)
    if periods < len(arr):
        out[periods:] = arr[:-periods]
    return out


# ---------------------------------------------------------------------------
# Strictly Causal Multi-Factor Feature Generator
# ---------------------------------------------------------------------------


def _safe_div(num: np.ndarray, den: np.ndarray) -> np.ndarray:
    """Warning-free elementwise division returning NaN where denominator is non-positive or non-finite."""
    mask = np.isfinite(num) & np.isfinite(den) & (den > 0)
    out = np.full(len(num), np.nan, dtype=np.float64)
    np.divide(num, den, out=out, where=mask)
    return out


def _compute_core_series_features(df: pd.DataFrame, *, chan_b: int = 3) -> pd.DataFrame:
    """Compute all strictly causal own-series mid-term & short-term features."""
    out = df.copy()
    n = len(out)
    o = out["open"].to_numpy(dtype=np.float64)
    h = out["high"].to_numpy(dtype=np.float64)
    lo = out["low"].to_numpy(dtype=np.float64)
    c = out["close"].to_numpy(dtype=np.float64)
    amt = out["amount"].to_numpy(dtype=np.float64)
    vol = out["volume"].to_numpy(dtype=np.float64)

    # Row-local causal activity proxy: use amount when positive & finite, else volume
    activity = np.where(
        np.isfinite(amt) & (amt > 0),
        amt,
        np.where(np.isfinite(vol) & (vol > 0), vol, np.nan),
    )

    prev_c = _shift_arr(c, 1)
    ret_1d = _safe_div(c, prev_c) - 1.0
    log_c = np.log(c)
    log_ret_1d = np.where(np.isfinite(prev_c) & (prev_c > 0), log_c - np.log(np.where(prev_c > 0, prev_c, 1.0)), np.nan)

    # Multi-horizon returns
    for k in (5, 10, 20, 60, 120):
        pk = _shift_arr(c, k)
        out[f"ret_{k}d"] = _safe_div(c, pk) - 1.0
    out["ret_1d"] = ret_1d
    out["log_ret_1d"] = log_ret_1d

    # Volatility & ATR
    rv20 = _causal_rolling_std(log_ret_1d, 20, 20) * np.sqrt(DEFAULT_TRADING_DAYS_PER_YEAR)
    rv60 = _causal_rolling_std(log_ret_1d, 60, 60) * np.sqrt(DEFAULT_TRADING_DAYS_PER_YEAR)
    vol_expansion = _safe_div(rv20, rv60)
    rv20_pct250 = _causal_rolling_pct_rank(rv20, 250, 60)

    tr = np.where(
        np.isfinite(prev_c),
        np.maximum(h - lo, np.maximum(np.abs(h - prev_c), np.abs(lo - prev_c))),
        h - lo,
    )
    atr14 = _causal_rolling_mean(tr, 14, 14)
    atr14_pct = _safe_div(atr14, c)
    amp20 = _causal_rolling_mean(_safe_div(h - lo, c), 20, 20)

    out["rv20"] = rv20
    out["rv60"] = rv60
    out["vol_expansion"] = vol_expansion
    out["rv20_pct250"] = rv20_pct250
    out["atr14"] = atr14
    out["atr14_pct"] = atr14_pct
    out["amp20"] = amp20

    # Moving averages, slopes, and distances
    ma5 = _causal_rolling_mean(c, 5, 5)
    ma10 = _causal_rolling_mean(c, 10, 10)
    ma20 = _causal_rolling_mean(c, 20, 20)
    ma60 = _causal_rolling_mean(c, 60, 60)
    ma120 = _causal_rolling_mean(c, 120, 120)
    ma250 = _causal_rolling_mean(c, 250, 250)

    ma20_s5 = _shift_arr(ma20, 5)
    ma60_s20 = _shift_arr(ma60, 20)
    ma120_s20 = _shift_arr(ma120, 20)

    out["ma5"] = ma5
    out["ma10"] = ma10
    out["ma20"] = ma20
    out["ma60"] = ma60
    out["ma120"] = ma120
    out["ma250"] = ma250
    out["dist_ma20"] = _safe_div(c, ma20) - 1.0
    out["dist_ma60"] = _safe_div(c, ma60) - 1.0
    out["dist_ma120"] = _safe_div(c, ma120) - 1.0
    out["dist_ma250"] = _safe_div(c, ma250) - 1.0
    out["ma20_slope5"] = _safe_div(ma20, ma20_s5) - 1.0
    out["ma60_slope20"] = _safe_div(ma60, ma60_s20) - 1.0
    out["ma120_slope20"] = _safe_div(ma120, ma120_s20) - 1.0

    # Acceleration / bubble exhaustion proxies (log-price quadratic convexity & runup)
    conv60 = _causal_log_convexity(log_c, 60)
    conv120 = _causal_log_convexity(log_c, 120)
    low120_c = _causal_rolling_min(c, 120, 60)
    low250_c = _causal_rolling_min(c, 250, 60)
    runup_120d = _safe_div(c, low120_c) - 1.0
    runup_250d = _safe_div(c, low250_c) - 1.0
    out["log_convexity_60"] = conv60
    out["log_convexity_120"] = conv120
    out["runup_120d"] = runup_120d
    out["runup_250d"] = runup_250d

    # Drawdown depth & slow-bleed vs panic speed classifier
    _, dd_120d, _ = _causal_rolling_peak_stats(c, 120, min_periods=40)
    high_250d_c, dd_250d, days_since_peak_250d = _causal_rolling_peak_stats(c, 250, min_periods=60)
    crash_speed_20d = np.where(
        np.isfinite(dd_250d) & np.isfinite(days_since_peak_250d),
        np.abs(np.minimum(dd_250d, 0.0)) / np.maximum(days_since_peak_250d, 1.0) * 20.0,
        np.nan,
    )
    fall_type = np.full(n, "none", dtype=object)
    in_dd = np.isfinite(dd_250d) & (dd_250d <= -0.15)
    is_panic = in_dd & (
        (days_since_peak_250d <= 40.0)
        | (crash_speed_20d >= 0.12)
        | (np.isfinite(vol_expansion) & (vol_expansion >= 1.35))
    )
    is_slow_bleed = in_dd & (~is_panic)
    fall_type[is_panic] = "panic"
    fall_type[is_slow_bleed] = "slow_bleed"

    out["high_250d_c"] = high_250d_c
    out["dd_120d"] = dd_120d
    out["dd_250d"] = dd_250d
    out["days_since_peak_250d"] = days_since_peak_250d
    out["crash_speed_20d"] = crash_speed_20d
    out["fall_type"] = fall_type

    # Short-term price-level structure (10/20/60d highs & lows)
    for w in (10, 20, 60):
        hw = _causal_rolling_max(h, w, w)
        lw = _causal_rolling_min(lo, w, w)
        out[f"high_{w}"] = hw
        out[f"low_{w}"] = lw
        out[f"prev_high_{w}"] = _shift_arr(hw, 1)
        out[f"prev_low_{w}"] = _shift_arr(lw, 1)
        span = hw - lw
        out[f"pos_{w}d"] = _safe_div(c - lw, span)

    # Causal Chan stroke & centre structure
    ch = chan(h, lo, b=chan_b)
    zg = ch["zg"].astype(np.float64)
    zd = ch["zd"].astype(np.float64)
    cdir = ch["direction"].astype(np.int8)
    buy3 = ch["buy3"].astype(bool)
    sell3 = ch["sell3"].astype(bool)
    chan_pos = np.full(n, "none", dtype=object)
    has_centre = np.isfinite(zg) & np.isfinite(zd)
    chan_pos[has_centre & (c > zg)] = "above"
    chan_pos[has_centre & (c < zd)] = "below"
    chan_pos[has_centre & (c >= zd) & (c <= zg)] = "inside"

    out["chan_zg"] = zg
    out["chan_zd"] = zd
    out["chan_dir"] = cdir
    out["chan_pos"] = chan_pos
    out["chan_buy3"] = buy3
    out["chan_sell3"] = sell3
    out["chan_dist_zg"] = _safe_div(c, zg) - 1.0
    out["chan_dist_zd"] = _safe_div(c, zd) - 1.0
    out["chan_buy3_20d"] = _causal_rolling_sum(buy3.astype(np.float64), 20, 1) >= 1.0
    out["chan_sell3_20d"] = _causal_rolling_sum(sell3.astype(np.float64), 20, 1) >= 1.0

    # Volume / activity contraction & expansion
    act_ma5 = _causal_rolling_mean(activity, 5, 5)
    act_ma20 = _causal_rolling_mean(activity, 20, 20)
    vol_ratio_1_20 = _safe_div(activity, act_ma20)
    vol_ratio_5_20 = _safe_div(act_ma5, act_ma20)
    vol_pct_250 = _causal_rolling_pct_rank(activity, 250, 60)
    dry_flag = np.where(np.isfinite(vol_pct_250), (vol_pct_250 <= 0.25).astype(np.float64), 0.0)
    had_dry_vol_20d = _causal_rolling_sum(dry_flag, 20, 1) >= 1.0

    out["activity"] = activity
    out["vol_ratio_1_20"] = vol_ratio_1_20
    out["vol_ratio_5_20"] = vol_ratio_5_20
    out["vol_pct_250"] = vol_pct_250
    out["had_dry_vol_20d"] = had_dry_vol_20d

    # Omori big-down-day cooling & dead-cat-bounce guard (aligned with bottom_dashboard.py)
    q05_raw = _causal_rolling_quantile(ret_1d, 250, 60, 0.05)
    drop_thresh = np.clip(q05_raw, -0.045, -0.020)
    is_big_drop = np.where(np.isfinite(ret_1d) & np.isfinite(drop_thresh), (ret_1d <= drop_thresh).astype(np.float64), np.nan)
    big_drops_15d = _causal_rolling_sum(is_big_drop, 15, 10)

    low60_c = _causal_rolling_min(c, 60, 40)
    low10_c = _causal_rolling_min(c, 10, 10)
    ret_10d = out["ret_10d"].to_numpy(dtype=np.float64)
    new_low_10d_vs_60d = (
        np.isfinite(low10_c)
        & np.isfinite(low60_c)
        & np.isfinite(dd_250d)
        & (low10_c <= low60_c * 1.005)
        & (dd_250d <= -0.12)
        & (
            (np.isfinite(ret_10d) & (ret_10d <= -0.03))
            | (np.isfinite(big_drops_15d) & (big_drops_15d >= 1.0))
            | (np.isfinite(vol_expansion) & (vol_expansion > 1.15))
        )
    )
    omori_active = (
        (np.isfinite(big_drops_15d) & (big_drops_15d >= 2.0))
        | (np.isfinite(vol_expansion) & (vol_expansion > 1.35))
        | new_low_10d_vs_60d
    )
    omori_cooled = (
        np.isfinite(big_drops_15d)
        & np.isfinite(vol_expansion)
        & (~omori_active)
        & (vol_expansion <= 1.25)
        & np.isfinite(days_since_peak_250d)
        & (days_since_peak_250d >= 20.0)
    )

    out["drop_thresh_250d"] = drop_thresh
    out["big_drops_15d"] = big_drops_15d
    out["new_low_10d_vs_60d"] = new_low_10d_vs_60d
    out["omori_active"] = omori_active
    out["omori_cooled"] = omori_cooled

    # Right-side confirmation & short-term reversal cues
    above_ma20 = np.isfinite(ma20) & (c >= ma20)
    prev_ma20 = _shift_arr(ma20, 1)
    ma20_reclaim = above_ma20 & np.isfinite(prev_c) & np.isfinite(prev_ma20) & (prev_c < prev_ma20)
    ma20_reclaim_5d = above_ma20 & (_causal_rolling_sum(ma20_reclaim.astype(np.float64), 5, 1) >= 1.0)
    ma20_flattening = np.isfinite(out["ma20_slope5"]) & (out["ma20_slope5"].to_numpy() >= -0.005)
    prior_low_10 = _shift_arr(out["low_10"].to_numpy(dtype=np.float64), 10)
    higher_low_10d = np.isfinite(out["low_10"]) & np.isfinite(prior_low_10) & (out["low_10"].to_numpy() > prior_low_10)
    bull_reversal_bar = np.isfinite(prev_c) & (c > prev_c) & (c > o)

    out["above_ma20"] = above_ma20
    out["ma20_reclaim"] = ma20_reclaim
    out["ma20_reclaim_5d"] = ma20_reclaim_5d
    out["ma20_flattening"] = ma20_flattening
    out["higher_low_10d"] = higher_low_10d
    out["bull_reversal_bar"] = bull_reversal_bar

    # Continuous diagnostic Top Exhaustion Score (0-100, diagnostic layer ONLY)
    s_dist = np.clip((np.nan_to_num(out["dist_ma120"].to_numpy(), nan=-1.0) - 0.10) / 0.25, 0.0, 1.0)
    s_runup = np.clip((np.nan_to_num(runup_250d, nan=0.0) - 0.30) / 0.50, 0.0, 1.0)
    s_conv = np.clip(np.nan_to_num(conv60, nan=0.0) / 0.12, 0.0, 1.0)
    s_vol = np.clip((np.nan_to_num(rv20_pct250, nan=0.0) - 0.50) / 0.45, 0.0, 1.0)
    out["top_exhaustion_score"] = np.round((0.35 * s_dist + 0.30 * s_runup + 0.15 * s_conv + 0.20 * s_vol) * 100.0, 2)

    return out


def compute_multifactor_features(
    ohlcv: pd.DataFrame,
    market_ohlcv: pd.DataFrame | None = None,
    valuation_df: pd.DataFrame | None = None,
    breadth_df: pd.DataFrame | None = None,
    *,
    chan_b: int = 3,
    market_features: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Build strictly causal Two-Layer (Mid-term + Short-term) feature table.

    Truncating ``ohlcv``, ``market_ohlcv``, ``valuation_df``, and ``breadth_df`` at
    day ``t`` produces bit-identical values at row ``t``.
    """
    base = normalize_ohlcv(ohlcv)
    feats = _compute_core_series_features(base, chan_b=chan_b)

    # Market index context (defaults to own series when both market_ohlcv & market_features are None)
    if market_ohlcv is None and market_features is None:
        mkt_cols = {
            "mkt_close": feats["close"].to_numpy(dtype=np.float64),
            "mkt_ma20": feats["ma20"].to_numpy(dtype=np.float64),
            "mkt_ma60": feats["ma60"].to_numpy(dtype=np.float64),
            "mkt_ma120": feats["ma120"].to_numpy(dtype=np.float64),
            "mkt_ma250": feats["ma250"].to_numpy(dtype=np.float64),
            "mkt_ma60_slope20": feats["ma60_slope20"].to_numpy(dtype=np.float64),
            "mkt_ma120_slope20": feats["ma120_slope20"].to_numpy(dtype=np.float64),
            "mkt_dd_250d": feats["dd_250d"].to_numpy(dtype=np.float64),
            "mkt_ret_20d": feats["ret_20d"].to_numpy(dtype=np.float64),
            "mkt_vol_expansion": feats["vol_expansion"].to_numpy(dtype=np.float64),
            "mkt_omori_cooled": feats["omori_cooled"].to_numpy(dtype=bool),
            "mkt_above_ma20": feats["above_ma20"].to_numpy(dtype=bool),
        }
    else:
        mkt_feats = (
            market_features
            if market_features is not None
            else _compute_core_series_features(normalize_ohlcv(market_ohlcv), chan_b=chan_b)
        )
        src_cols = [
            "close",
            "ma20",
            "ma60",
            "ma120",
            "ma250",
            "ma60_slope20",
            "ma120_slope20",
            "dd_250d",
            "ret_20d",
            "vol_expansion",
            "omori_cooled",
            "above_ma20",
        ]
        aligned = align_context_pit(feats["date"], mkt_feats, src_cols, lag_days=0)
        mkt_cols = {
            f"mkt_{c}": (aligned[c] > 0.5) if c in {"omori_cooled", "above_ma20"} else aligned[c]
            for c in src_cols
        }

    for k, v in mkt_cols.items():
        feats[k] = v

    mc = feats["mkt_close"].to_numpy(dtype=np.float64)
    m60 = feats["mkt_ma60"].to_numpy(dtype=np.float64)
    m120 = feats["mkt_ma120"].to_numpy(dtype=np.float64)
    ms60 = feats["mkt_ma60_slope20"].to_numpy(dtype=np.float64)
    mdd = feats["mkt_dd_250d"].to_numpy(dtype=np.float64)

    feats["mkt_above_ma60"] = np.isfinite(mc) & np.isfinite(m60) & (mc >= m60)
    feats["mkt_above_ma120"] = np.isfinite(mc) & np.isfinite(m120) & (mc >= m120)

    regime = np.full(len(feats), "range", dtype=object)
    is_bull = np.isfinite(mdd) & (mdd > -0.10) & feats["mkt_above_ma120"].to_numpy() & (np.nan_to_num(ms60, nan=-1.0) >= 0.0)
    is_bear = np.isfinite(mdd) & ((mdd <= -0.20) | ((~feats["mkt_above_ma120"].to_numpy()) & (np.nan_to_num(ms60, nan=0.0) < -0.02)))
    regime[is_bull] = "bull"
    regime[is_bear] = "bear"
    feats["mkt_regime"] = regime

    # Optional PIT valuation context (ERP & PBN percentiles)
    if valuation_df is not None and not valuation_df.empty:
        val_aligned = align_context_pit(
            feats["date"],
            valuation_df,
            ["erp", "erp_pct", "pbn_ratio", "pbn_pct"],
            lag_days=0,
            max_stale_rows=20,
        )
        feats["erp"] = val_aligned["erp"]
        feats["erp_pct"] = val_aligned["erp_pct"]
        feats["pbn_ratio"] = val_aligned["pbn_ratio"]
        feats["pbn_pct"] = val_aligned["pbn_pct"]
        e_arr = val_aligned["erp_pct"]
        p_arr = val_aligned["pbn_pct"]
        both_ok = np.isfinite(e_arr) & np.isfinite(p_arr)
        feats["val_score"] = np.where(
            both_ok,
            0.5 * (e_arr + p_arr),
            np.where(np.isfinite(e_arr), e_arr, p_arr),
        )
    else:
        for col in ("erp", "erp_pct", "pbn_ratio", "pbn_pct", "val_score"):
            feats[col] = np.nan

    # Optional PIT market breadth context
    if breadth_df is not None and not breadth_df.empty:
        br_aligned = align_context_pit(
            feats["date"],
            breadth_df,
            ["red", "P20", "lu", "ld"],
            lag_days=0,
            max_stale_rows=10,
        )
        feats["breadth_red"] = br_aligned["red"]
        feats["breadth_p20"] = br_aligned["P20"]
    else:
        feats["breadth_red"] = np.nan
        feats["breadth_p20"] = np.nan

    return feats


# ---------------------------------------------------------------------------
# Strategy Signal Generators (strictly causal functions of features)
# ---------------------------------------------------------------------------


def _rolling_any(mask: np.ndarray, window: int) -> np.ndarray:
    return _causal_rolling_sum(mask.astype(np.float64), window, 1) >= 1.0


def signal_top_baseline_dist(feats: pd.DataFrame, params: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    """Single-factor top baseline: distance above MA120 >= dist_th."""
    dist_th = float(params.get("dist_th", 0.25))
    dist = feats["dist_ma120"].to_numpy(dtype=np.float64)
    alert = np.isfinite(dist) & (dist >= dist_th)
    return alert, alert


def signal_top_baseline_vol(feats: pd.DataFrame, params: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    """Single-factor top baseline: volatility expansion >= vol_th."""
    vol_th = float(params.get("vol_th", 1.45))
    ve = feats["vol_expansion"].to_numpy(dtype=np.float64)
    alert = np.isfinite(ve) & (ve >= vol_th)
    return alert, alert


def signal_top_resonance_ohlcv(feats: pd.DataFrame, params: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    """OHLCV-only Two-Layer Top Risk Resonance: overextension+accel arming + structural break."""
    dist_th = float(params.get("dist_th", 0.25))
    runup_th = float(params.get("runup_th", 0.45))
    arm_window = int(params.get("arm_window", 25))
    break_mode = str(params.get("break_mode", "ma20_slope"))

    dist120 = feats["dist_ma120"].to_numpy(dtype=np.float64)
    runup250 = feats["runup_250d"].to_numpy(dtype=np.float64)
    conv60 = feats["log_convexity_60"].to_numpy(dtype=np.float64)
    rv_pct = feats["rv20_pct250"].to_numpy(dtype=np.float64)
    c = feats["close"].to_numpy(dtype=np.float64)
    ma20 = feats["ma20"].to_numpy(dtype=np.float64)
    ma20_s5 = feats["ma20_slope5"].to_numpy(dtype=np.float64)
    prev_l10 = feats["prev_low_10"].to_numpy(dtype=np.float64)

    accel_or_vol = (np.isfinite(conv60) & (conv60 > 0.0)) | (np.isfinite(rv_pct) & (rv_pct >= 0.70))
    armed_raw = np.isfinite(dist120) & (dist120 >= dist_th) & np.isfinite(runup250) & (runup250 >= runup_th) & accel_or_vol
    armed = _rolling_any(armed_raw, arm_window)

    below_ma20 = np.isfinite(ma20) & (c < ma20)
    if break_mode == "ma20_slope":
        brk = below_ma20 & np.isfinite(ma20_s5) & (ma20_s5 < 0.0)
    elif break_mode == "ma20_or_l10":
        brk = below_ma20 | (np.isfinite(prev_l10) & (c < prev_l10))
    else:
        brk = below_ma20
    return armed & brk, armed


def signal_top_resonance_full(feats: pd.DataFrame, params: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    """Full Two-Layer Top Risk Resonance: PIT Valuation Expensive + Overextension + Short-term Break."""
    dist_th = float(params.get("dist_th", 0.20))
    runup_th = float(params.get("runup_th", 0.45))
    erp_max = float(params.get("erp_max", 0.30))
    arm_window = int(params.get("arm_window", 25))
    break_mode = str(params.get("break_mode", "ma20"))

    dist120 = feats["dist_ma120"].to_numpy(dtype=np.float64)
    runup250 = feats["runup_250d"].to_numpy(dtype=np.float64)
    erp_pct = feats["erp_pct"].to_numpy(dtype=np.float64)
    c = feats["close"].to_numpy(dtype=np.float64)
    ma20 = feats["ma20"].to_numpy(dtype=np.float64)
    ma20_s5 = feats["ma20_slope5"].to_numpy(dtype=np.float64)

    has_erp = np.isfinite(erp_pct)
    # When PIT valuation exists, require expensive market (erp_pct <= erp_max).
    # When valuation history is unavailable (pre-2007 or external markets), require stricter price overextension.
    mid_cond = np.where(
        has_erp,
        np.isfinite(dist120) & (dist120 >= dist_th) & np.isfinite(runup250) & (runup250 >= runup_th) & (erp_pct <= erp_max),
        np.isfinite(dist120) & (dist120 >= dist_th + 0.12) & np.isfinite(runup250) & (runup250 >= runup_th + 0.20),
    )
    armed = _rolling_any(mid_cond, arm_window)

    below_ma20 = np.isfinite(ma20) & (c < ma20)
    if break_mode == "ma20_slope":
        brk = below_ma20 & np.isfinite(ma20_s5) & (ma20_s5 < 0.0)
    else:
        brk = below_ma20
    return armed & brk, armed


def signal_bottom_baseline_dd(feats: pd.DataFrame, params: dict[str, Any]) -> np.ndarray:
    """Single-factor bottom baseline: raw 250d drawdown <= dd_th (naive knife catching)."""
    dd_th = float(params.get("dd_th", -0.22))
    dd = feats["dd_250d"].to_numpy(dtype=np.float64)
    return np.isfinite(dd) & (dd <= dd_th)


def signal_bottom_baseline_ma20(feats: pd.DataFrame, params: dict[str, Any]) -> np.ndarray:
    """Single-factor bottom baseline: drawdown + MA20 reclaim (no Omori/regime/valuation)."""
    dd_th = float(params.get("dd_th", -0.20))
    dd = feats["dd_250d"].to_numpy(dtype=np.float64)
    return np.isfinite(dd) & (dd <= dd_th) & feats["ma20_reclaim_5d"].to_numpy(dtype=bool)


def signal_bottom_resonance_ohlcv(feats: pd.DataFrame, params: dict[str, Any]) -> np.ndarray:
    """OHLCV-only Two-Layer Bottom Resonance: Index+Asset DD + Omori Cooling + MA20 Right-Side."""
    dd_th = float(params.get("dd_th", -0.22))
    mkt_dd_th = float(params.get("mkt_dd_th", -0.10))
    min_days_peak = float(params.get("min_days_peak", 25))

    dd = feats["dd_250d"].to_numpy(dtype=np.float64)
    mdd = feats["mkt_dd_250d"].to_numpy(dtype=np.float64)
    age = feats["days_since_peak_250d"].to_numpy(dtype=np.float64)
    cooled = feats["omori_cooled"].to_numpy(dtype=bool)
    above_ma20 = feats["above_ma20"].to_numpy(dtype=bool)
    ma20_flat = feats["ma20_flattening"].to_numpy(dtype=bool)
    dry_or_hl = feats["had_dry_vol_20d"].to_numpy(dtype=bool) | feats["higher_low_10d"].to_numpy(dtype=bool)

    return (
        np.isfinite(dd)
        & (dd <= dd_th)
        & np.isfinite(mdd)
        & (mdd <= mkt_dd_th)
        & np.isfinite(age)
        & (age >= min_days_peak)
        & cooled
        & above_ma20
        & ma20_flat
        & dry_or_hl
    )


def signal_bottom_resonance_full(feats: pd.DataFrame, params: dict[str, Any]) -> np.ndarray:
    """Full Two-Layer Bottom Resonance: PIT Valuation Floor + Asset DD + Omori Cooling + Right-Side."""
    dd_th = float(params.get("dd_th", -0.20))
    val_th = float(params.get("val_th", 0.70))
    min_days_peak = float(params.get("min_days_peak", 20))
    require_ma20_flat = bool(params.get("require_ma20_flat", True))

    dd = feats["dd_250d"].to_numpy(dtype=np.float64)
    mdd = feats["mkt_dd_250d"].to_numpy(dtype=np.float64)
    val_score = feats["val_score"].to_numpy(dtype=np.float64)
    age = feats["days_since_peak_250d"].to_numpy(dtype=np.float64)
    cooled = feats["omori_cooled"].to_numpy(dtype=bool)
    above_ma20 = feats["above_ma20"].to_numpy(dtype=bool)
    ma20_flat = feats["ma20_flattening"].to_numpy(dtype=bool) if require_ma20_flat else np.ones(len(feats), dtype=bool)

    has_val = np.isfinite(val_score)
    odds_ok = np.where(has_val, val_score >= val_th, np.isfinite(mdd) & (mdd <= -0.20))

    return (
        np.isfinite(dd)
        & (dd <= dd_th)
        & odds_ok
        & np.isfinite(age)
        & (age >= min_days_peak)
        & cooled
        & above_ma20
        & ma20_flat
    )


def signal_swing_baseline_pullback(feats: pd.DataFrame, params: dict[str, Any]) -> np.ndarray:
    """Single-factor naive pullback near 20d low without mid-term regime gate."""
    c = feats["close"].to_numpy(dtype=np.float64)
    prev_c = _shift_arr(c, 1)
    prev_l20 = feats["prev_low_20"].to_numpy(dtype=np.float64)
    atr14 = feats["atr14"].to_numpy(dtype=np.float64)
    return (
        np.isfinite(prev_l20)
        & np.isfinite(atr14)
        & np.isfinite(prev_c)
        & (c >= prev_l20)
        & (c <= prev_l20 + 1.0 * atr14)
        & (c > prev_c)
    )


def signal_swing_baseline_breakout(feats: pd.DataFrame, params: dict[str, Any]) -> np.ndarray:
    """Single-factor naive first 20d high breakout without mid-term regime gate."""
    c = feats["close"].to_numpy(dtype=np.float64)
    prev_h20 = feats["prev_high_20"].to_numpy(dtype=np.float64)
    above = np.isfinite(prev_h20) & (c > prev_h20)
    prev_above = np.concatenate([[False], above[:-1]])
    return above & (~prev_above)


def signal_swing_resonance_pullback(feats: pd.DataFrame, params: dict[str, Any]) -> np.ndarray:
    """Two-Layer Short-Term Pullback Resonance: Mid-term uptrend gate + MA20 contraction pullback."""
    vol_max = float(params.get("vol_max", 1.10))
    band_atr = float(params.get("pull_band_atr", 0.75))

    c = feats["close"].to_numpy(dtype=np.float64)
    lo = feats["low"].to_numpy(dtype=np.float64)
    ma20 = feats["ma20"].to_numpy(dtype=np.float64)
    ma60 = feats["ma60"].to_numpy(dtype=np.float64)
    atr14 = feats["atr14"].to_numpy(dtype=np.float64)
    vr5_20 = feats["vol_ratio_5_20"].to_numpy(dtype=np.float64)
    m_dd = feats["mkt_dd_250d"].to_numpy(dtype=np.float64)
    top_score = feats["top_exhaustion_score"].to_numpy(dtype=np.float64)

    mid_gate = (
        feats["mkt_above_ma60"].to_numpy(dtype=bool)
        & np.isfinite(ma60)
        & (c > ma60)
        & np.isfinite(m_dd)
        & (m_dd > -0.20)
        & (top_score < 75.0)
    )
    near_ma20 = np.isfinite(ma20) & np.isfinite(atr14) & (lo <= ma20 + 0.5 * atr14) & (c >= ma20 - 0.25 * atr14) & (c <= ma20 + band_atr * atr14)
    vol_ok = (~np.isfinite(vr5_20)) | (vr5_20 <= vol_max)
    bull_bar = feats["bull_reversal_bar"].to_numpy(dtype=bool)
    return mid_gate & near_ma20 & vol_ok & bull_bar


def signal_swing_resonance_breakout(feats: pd.DataFrame, params: dict[str, Any]) -> np.ndarray:
    """Two-Layer Short-Term Breakout Resonance: Mid-term uptrend gate + controlled 20d breakout."""
    dist_max = float(params.get("dist_max", 0.09))
    vol_min = float(params.get("vol_min", 1.15))

    c = feats["close"].to_numpy(dtype=np.float64)
    ma60 = feats["ma60"].to_numpy(dtype=np.float64)
    prev_h20 = feats["prev_high_20"].to_numpy(dtype=np.float64)
    dist20 = feats["dist_ma20"].to_numpy(dtype=np.float64)
    vr1_20 = feats["vol_ratio_1_20"].to_numpy(dtype=np.float64)
    vpct = feats["vol_pct_250"].to_numpy(dtype=np.float64)
    m_dd = feats["mkt_dd_250d"].to_numpy(dtype=np.float64)
    top_score = feats["top_exhaustion_score"].to_numpy(dtype=np.float64)

    mid_gate = (
        feats["mkt_above_ma60"].to_numpy(dtype=bool)
        & np.isfinite(ma60)
        & (c > ma60)
        & np.isfinite(m_dd)
        & (m_dd > -0.20)
        & (top_score < 75.0)
    )
    above = np.isfinite(prev_h20) & (c > prev_h20)
    prev_above = np.concatenate([[False], above[:-1]])
    first_break = above & (~prev_above)
    not_chasing = np.isfinite(dist20) & (dist20 <= dist_max)
    vol_ok = ((~np.isfinite(vr1_20)) | (vr1_20 >= vol_min)) & ((~np.isfinite(vpct)) | (vpct < 0.96))
    return mid_gate & first_break & not_chasing & vol_ok


def signal_swing_resonance_chan(feats: pd.DataFrame, params: dict[str, Any]) -> np.ndarray:
    """Two-Layer Breakout Resonance + Causal Chan Centre/Stroke Ablation."""
    base_sig = signal_swing_resonance_breakout(feats, params)
    chan_mode = str(params.get("chan_mode", "above_zg"))
    chan_pos = feats["chan_pos"].to_numpy(dtype=object)
    chan_dir = feats["chan_dir"].to_numpy(dtype=np.int8)
    if chan_mode == "above_zg":
        chan_ok = (chan_pos == "above") & (chan_dir == 1)
    else:
        chan_ok = ((chan_pos == "above") | (chan_pos == "inside")) & (chan_dir == 1)
    return base_sig & chan_ok


# ---------------------------------------------------------------------------
# Strict T+1 Trade & Top-Defense Simulators + Metrics
# ---------------------------------------------------------------------------


def compute_max_drawdown(nav: np.ndarray) -> float:
    """Return peak-to-trough maximum drawdown (negative float, e.g. -0.25)."""
    arr = np.asarray(nav, dtype=np.float64)
    arr = arr[np.isfinite(arr)]
    if len(arr) == 0:
        return 0.0
    peaks = np.maximum.accumulate(arr)
    dd = np.where(peaks > 0, arr / peaks - 1.0, 0.0)
    return float(np.min(dd))


def summarize_trade_metrics(
    trades: pd.DataFrame,
    daily_nav: np.ndarray | None = None,
    bh_nav: np.ndarray | None = None,
) -> dict[str, Any]:
    """Compute exact win rate, payoff ratio, expectancy, profit factor, and MDD."""
    if trades is None or trades.empty:
        out: dict[str, Any] = {
            "n": 0,
            "win_rate": None,
            "avg_win": None,
            "avg_loss": None,
            "payoff_ratio": None,
            "expectancy": None,
            "profit_factor": None,
            "median_ret": None,
            "worst_trade": None,
            "avg_bars": None,
            "stop_rate": None,
            "tp_rate": None,
            "trade_mdd": 0.0,
        }
    else:
        rets = pd.to_numeric(trades["net_ret"], errors="coerce").dropna().to_numpy(dtype=np.float64)
        n = int(len(rets))
        wins = rets[rets > 0]
        losses = rets[rets <= 0]
        win_rate = float(len(wins) / n) if n else None
        avg_win = float(np.mean(wins)) if len(wins) else 0.0
        avg_loss = float(np.mean(losses)) if len(losses) else 0.0
        payoff_ratio = (
            float(avg_win / abs(avg_loss))
            if len(wins) and len(losses) and abs(avg_loss) > 1e-12
            else (None if not len(wins) else float("inf"))
        )
        gross_win = float(np.sum(wins)) if len(wins) else 0.0
        gross_loss = float(abs(np.sum(losses))) if len(losses) else 0.0
        profit_factor = (
            float(gross_win / gross_loss)
            if gross_loss > 1e-12
            else (None if gross_win == 0.0 else float("inf"))
        )
        # Sequential compounded trade equity MDD
        tr_curve = np.cumprod(np.concatenate([[1.0], np.maximum(1.0 + rets, 1e-6)]))
        out = {
            "n": n,
            "win_rate": round(win_rate, 4) if win_rate is not None else None,
            "avg_win": round(avg_win, 5),
            "avg_loss": round(avg_loss, 5),
            "payoff_ratio": round(payoff_ratio, 3) if payoff_ratio is not None and np.isfinite(payoff_ratio) else None,
            "expectancy": round(float(np.mean(rets)), 5) if n else None,
            "profit_factor": round(profit_factor, 3) if profit_factor is not None and np.isfinite(profit_factor) else None,
            "median_ret": round(float(np.median(rets)), 5) if n else None,
            "worst_trade": round(float(np.min(rets)), 5) if n else None,
            "avg_bars": round(float(trades["bars"].mean()), 2) if "bars" in trades and n else None,
            "stop_rate": round(float(trades["stopped"].mean()), 4) if "stopped" in trades and n else None,
            "tp_rate": round(float(trades["tp_hit"].mean()), 4) if "tp_hit" in trades and n else None,
            "trade_mdd": round(compute_max_drawdown(tr_curve), 4),
        }

    if daily_nav is not None and len(daily_nav) > 1:
        nav = np.asarray(daily_nav, dtype=np.float64)
        years = max((len(nav) - 1) / DEFAULT_TRADING_DAYS_PER_YEAR, 1.0 / DEFAULT_TRADING_DAYS_PER_YEAR)
        tot = float(nav[-1] / nav[0] - 1.0)
        cagr = float((nav[-1] / nav[0]) ** (1.0 / years) - 1.0) if nav[-1] > 0 else -1.0
        mdd = compute_max_drawdown(nav)
        out["total_return"] = round(tot, 4)
        out["cagr"] = round(cagr, 4)
        out["max_drawdown"] = round(mdd, 4)
        out["calmar"] = round(cagr / abs(mdd), 3) if abs(mdd) > 1e-9 else None
    if bh_nav is not None and len(bh_nav) > 1:
        bh = np.asarray(bh_nav, dtype=np.float64)
        years = max((len(bh) - 1) / DEFAULT_TRADING_DAYS_PER_YEAR, 1.0 / DEFAULT_TRADING_DAYS_PER_YEAR)
        bh_tot = float(bh[-1] / bh[0] - 1.0)
        bh_cagr = float((bh[-1] / bh[0]) ** (1.0 / years) - 1.0) if bh[-1] > 0 else -1.0
        bh_mdd = compute_max_drawdown(bh)
        out["bh_return"] = round(bh_tot, 4)
        out["bh_cagr"] = round(bh_cagr, 4)
        out["bh_max_drawdown"] = round(bh_mdd, 4)
    return out


def simulate_long_trades(
    feats: pd.DataFrame,
    entry_signal: np.ndarray,
    cfg: TradeConfig,
    *,
    symbol: str = "",
    signal_start_date: str | None = None,
    signal_end_date: str | None = None,
    max_exit_date: str | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Simulate non-overlapping strict T+1 long trades with ATR/structure stop & staged TP.

    Rules:
      - Signal on bar ``i`` close -> enter at bar ``i + 1`` open.
      - Entry fee ``c_in = round_trip_cost / 2`` charged on buy, ``c_out = round_trip_cost / 2``
        charged on each exited tranche (total round-trip cost ~ 0.30%).
      - Strict T+1: cannot sell on entry day ``i + 1``.
        * Stop-loss is checked on close of bar ``d >= i + 1``; if breached, remaining
          shares exit at bar ``d + 1`` open (first non-limit-down open if limit_pct set).
        * Staged take-profit (``tp_fraction`` of initial shares) checked from bar ``d >= i + 2``:
          if ``high[d] >= target``, fills at ``max(open[d], target)`` and optionally lifts
          stop on remaining shares to breakeven (``entry_open``).
        * Time exit at ``d = i + max_hold`` close (guaranteed ``d > i + 1`` when ``max_hold >= 2``).
      - When ``max_exit_date`` is given (e.g., training cutoff), trades whose exit date exceeds
        ``max_exit_date`` are discarded so ZERO test-period outcomes leak into training!
    """
    n = len(feats)
    dates = feats["date"].to_numpy(dtype="U10")
    o = feats["open"].to_numpy(dtype=np.float64)
    h = feats["high"].to_numpy(dtype=np.float64)
    c = feats["close"].to_numpy(dtype=np.float64)
    atr = feats["atr14"].to_numpy(dtype=np.float64) if "atr14" in feats else np.full(n, np.nan)
    prev_l20 = feats["prev_low_20"].to_numpy(dtype=np.float64) if "prev_low_20" in feats else np.full(n, np.nan)
    sig = np.asarray(entry_signal, dtype=bool)

    c_in = cfg.round_trip_cost * 0.5
    c_out = cfg.round_trip_cost - c_in

    # Daily equity tracking over [0..n-1]
    nav = np.ones(n, dtype=np.float64)
    bh_nav = np.ones(n, dtype=np.float64)
    for t in range(1, n):
        bh_nav[t] = bh_nav[t - 1] * (c[t] / c[t - 1])

    trades: list[dict[str, Any]] = []
    cash = 1.0
    shares = 0.0
    in_pos = False
    entry_idx = -1
    sig_idx = -1
    entry_open = 0.0
    entry_nav_before = 1.0
    active_stop: float | None = None
    target_px: float | None = None
    tp_hit = False
    realized_proceeds = 0.0
    pending_entry_from = -1
    pending_stop_exit = False
    cooldown_until = -1
    max_exit_bar = -1
    trade_min_close = np.inf
    trade_max_close = -np.inf

    for t in range(n):
        # 1. Execute pending stop-loss exit at bar t open (from bar t-1 close breach)
        if in_pos and pending_stop_exit:
            can_sell = True
            if cfg.limit_pct is not None and t > 0:
                can_sell = o[t] > c[t - 1] * (1.0 - cfg.limit_pct) + 1e-6
            if can_sell:
                exit_px = o[t]
                proceeds = shares * exit_px * (1.0 - c_out)
                cash += proceeds
                realized_proceeds += proceeds
                net_ret = cash / entry_nav_before - 1.0
                gross_ret = (net_ret + 1.0) / ((1.0 - c_in) * (1.0 - c_out)) - 1.0
                if max_exit_date is None or dates[t] <= max_exit_date:
                    trades.append(
                        {
                            "symbol": symbol,
                            "signal_date": dates[sig_idx],
                            "entry_date": dates[entry_idx],
                            "exit_date": dates[t],
                            "entry_year": int(dates[sig_idx][:4]),
                            "bars": int(t - entry_idx),
                            "entry_px": round(entry_open, 4),
                            "exit_px": round(exit_px, 4),
                            "gross_ret": float(gross_ret),
                            "net_ret": float(net_ret),
                            "stopped": True,
                            "tp_hit": bool(tp_hit),
                            "exit_reason": "stop_loss",
                            "intra_mdd": float(trade_min_close / entry_open - 1.0) if np.isfinite(trade_min_close) else 0.0,
                            "intra_mfe": float(trade_max_close / entry_open - 1.0) if np.isfinite(trade_max_close) else 0.0,
                        }
                    )
                shares = 0.0
                in_pos = False
                pending_stop_exit = False
                cooldown_until = t + cfg.cooldown_bars

        # 2. Execute pending T+1 entry at bar t open (from signal on bar t-1 close)
        if (not in_pos) and pending_entry_from >= 0:
            i = pending_entry_from
            pending_entry_from = -1
            can_buy = True
            if cfg.limit_pct is not None and t > 0:
                can_buy = o[t] < c[t - 1] * (1.0 + cfg.limit_pct) - 1e-6
            if cfg.max_open_gap is not None and t > 0:
                can_buy = can_buy and ((o[t] / c[t - 1] - 1.0) <= cfg.max_open_gap)
            # Only open if enough bars remain for at least T+1 holding
            if can_buy and t + 1 < n:
                entry_open = o[t]
                entry_nav_before = cash
                shares = (cash * (1.0 - c_in)) / entry_open
                cash = 0.0
                in_pos = True
                entry_idx = t
                sig_idx = i
                tp_hit = False
                realized_proceeds = 0.0
                pending_stop_exit = False
                max_exit_bar = min(i + cfg.max_hold, n - 1)
                trade_min_close = c[t]
                trade_max_close = c[t]

                # Causal ATR / structure stop-loss computed strictly from bar i features + bar t open
                atr_i = atr[i] if np.isfinite(atr[i]) and atr[i] > 0 else entry_open * 0.025
                if cfg.stop_atr_mult is not None:
                    atr_stop = entry_open - cfg.stop_atr_mult * atr_i
                    if cfg.use_struct_stop and np.isfinite(prev_l20[i]) and prev_l20[i] < entry_open:
                        active_stop = max(atr_stop, prev_l20[i] * 0.995)
                        # Guard against overly tight structural stop (< 0.8 ATR)
                        active_stop = min(active_stop, entry_open - 0.8 * atr_i)
                    else:
                        active_stop = atr_stop
                else:
                    active_stop = None

                if cfg.tp_atr_mult is not None:
                    target_px = entry_open + cfg.tp_atr_mult * atr_i
                else:
                    target_px = None

        # 3. Intraday / close management for active position
        if in_pos:
            trade_min_close = min(trade_min_close, c[t])
            trade_max_close = max(trade_max_close, c[t])

            # Staged Take-Profit starts strictly from bar t > entry_idx (T+1 rule!)
            if (
                t > entry_idx
                and (not tp_hit)
                and (target_px is not None)
                and (cfg.tp_fraction > 0.0)
                and (h[t] >= target_px)
            ):
                fill_px = max(o[t], target_px)
                sell_shares = shares * cfg.tp_fraction
                proceeds = sell_shares * fill_px * (1.0 - c_out)
                cash += proceeds
                realized_proceeds += proceeds
                shares -= sell_shares
                tp_hit = True
                if cfg.trail_breakeven_after_tp and active_stop is not None:
                    active_stop = max(active_stop, entry_open)

            # Time exit at close of max_exit_bar (only if t > entry_idx to obey T+1)
            if t >= max_exit_bar and t > entry_idx:
                exit_px = c[t]
                proceeds = shares * exit_px * (1.0 - c_out)
                cash += proceeds
                realized_proceeds += proceeds
                net_ret = cash / entry_nav_before - 1.0
                gross_ret = (net_ret + 1.0) / ((1.0 - c_in) * (1.0 - c_out)) - 1.0
                if max_exit_date is None or dates[t] <= max_exit_date:
                    trades.append(
                        {
                            "symbol": symbol,
                            "signal_date": dates[sig_idx],
                            "entry_date": dates[entry_idx],
                            "exit_date": dates[t],
                            "entry_year": int(dates[sig_idx][:4]),
                            "bars": int(t - entry_idx),
                            "entry_px": round(entry_open, 4),
                            "exit_px": round(exit_px, 4),
                            "gross_ret": float(gross_ret),
                            "net_ret": float(net_ret),
                            "stopped": False,
                            "tp_hit": bool(tp_hit),
                            "exit_reason": "time_exit",
                            "intra_mdd": float(trade_min_close / entry_open - 1.0),
                            "intra_mfe": float(trade_max_close / entry_open - 1.0),
                        }
                    )
                shares = 0.0
                in_pos = False
                pending_stop_exit = False
                cooldown_until = t + cfg.cooldown_bars
            elif active_stop is not None and c[t] < active_stop and t + 1 < n:
                # Close-of-day stop breach -> execute next open (obeys T+1 even if t == entry_idx)
                pending_stop_exit = True

        # 4. Mark-to-market daily NAV
        nav[t] = cash + shares * c[t]

        # 5. Check new entry signal on bar t close (to execute at bar t+1 open)
        if (not in_pos) and t > cooldown_until and t + 2 < n and sig[t]:
            in_win = True
            if signal_start_date is not None and dates[t] < signal_start_date:
                in_win = False
            if signal_end_date is not None and dates[t] > signal_end_date:
                in_win = False
            if in_win:
                pending_entry_from = t

    trade_df = pd.DataFrame(trades)
    equity_df = pd.DataFrame({"date": dates, "nav": nav, "bh_nav": bh_nav})
    return trade_df, equity_df


def evaluate_fixed_horizons(
    feats: pd.DataFrame,
    entry_signal: np.ndarray,
    *,
    horizons: tuple[int, ...] = (20, 60, 120),
    dedup_gap: int = 20,
    round_trip_cost: float = DEFAULT_ROUND_TRIP_COST,
    symbol: str = "",
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """Evaluate deduplicated T+1 entry signals across fixed forward horizons (20d/60d/120d)."""
    n = len(feats)
    dates = feats["date"].to_numpy(dtype="U10")
    o = feats["open"].to_numpy(dtype=np.float64)
    c = feats["close"].to_numpy(dtype=np.float64)
    sig = np.asarray(entry_signal, dtype=bool)
    c_factor = (1.0 - round_trip_cost * 0.5) ** 2

    rows: list[dict[str, Any]] = []
    last_fire = -10**9
    for i in range(n - 2):
        if not sig[i]:
            continue
        if start_date is not None and dates[i] < start_date:
            continue
        if end_date is not None and dates[i] > end_date:
            continue
        if i - last_fire < dedup_gap:
            continue
        last_fire = i
        entry = o[i + 1]
        rec: dict[str, Any] = {
            "symbol": symbol,
            "signal_date": dates[i],
            "entry_date": dates[i + 1],
            "entry_year": int(dates[i][:4]),
            "entry_px": float(entry),
        }
        for h_days in horizons:
            if i + h_days < n:
                gross = c[i + h_days] / entry - 1.0
                net = (1.0 + gross) * c_factor - 1.0
                mdd = float(np.min(c[i + 1 : i + h_days + 1]) / entry - 1.0)
                rec[f"ret_{h_days}d"] = float(net)
                rec[f"mdd_{h_days}d"] = mdd
                rec[f"known_{h_days}d"] = dates[i + h_days]
            else:
                rec[f"ret_{h_days}d"] = np.nan
                rec[f"mdd_{h_days}d"] = np.nan
                rec[f"known_{h_days}d"] = None
        rows.append(rec)
    return pd.DataFrame(rows)


def evaluate_top_events(
    feats: pd.DataFrame,
    alert_signal: np.ndarray,
    *,
    dedup_gap: int = 20,
    symbol: str = "",
    start_date: str | None = None,
    end_date: str | None = None,
    max_mature_date: str | None = None,
    warmup_bars: int = 250,
) -> tuple[pd.DataFrame, dict[str, float]]:
    """Evaluate deduplicated Top Risk alerts on H=60d and H=120d forward drawdowns vs base rate."""
    n = len(feats)
    if n <= warmup_bars + 61:
        return pd.DataFrame(), {
            "n_days_60": 0,
            "n_days_120": 0,
            "base_hit60_10": np.nan,
            "base_hit120_15": np.nan,
            "base_avg_mdd60": np.nan,
            "base_avg_mdd120": np.nan,
            "base_avg_ret60": np.nan,
            "base_avg_ret120": np.nan,
        }

    dates = feats["date"].to_numpy(dtype="U10")
    o = feats["open"].to_numpy(dtype=np.float64)
    c = feats["close"].to_numpy(dtype=np.float64)
    sig = np.asarray(alert_signal, dtype=bool)

    # Vectorized forward H=60d and H=120d minimum close & return from T+1 open
    idx_end = n - 61
    idx = np.arange(warmup_bars, idx_end)
    entries = o[idx + 1]
    min60_all = np.min(np.lib.stride_tricks.sliding_window_view(c[1:], 60), axis=1)
    m60_arr = min60_all[idx] / entries - 1.0
    r60_arr = c[idx + 60] / entries - 1.0

    m120_arr = np.full(len(idx), np.nan, dtype=np.float64)
    r120_arr = np.full(len(idx), np.nan, dtype=np.float64)
    has120_mask = (idx + 120) < n
    if has120_mask.any():
        min120_all = np.min(np.lib.stride_tricks.sliding_window_view(c[1:], 120), axis=1)
        i120 = idx[has120_mask]
        m120_arr[has120_mask] = min120_all[i120] / o[i120 + 1] - 1.0
        r120_arr[has120_mask] = c[i120 + 120] / o[i120 + 1] - 1.0

    in_win = np.ones(len(idx), dtype=bool)
    if start_date is not None:
        in_win &= dates[idx] >= start_date
    if end_date is not None:
        in_win &= dates[idx] <= end_date

    mat60 = in_win.copy()
    if max_mature_date is not None:
        mat60 &= dates[idx + 60] <= max_mature_date
    mat120 = in_win & has120_mask
    if max_mature_date is not None and mat120.any():
        mat120[mat120] &= dates[idx[mat120] + 120] <= max_mature_date

    events: list[dict[str, Any]] = []
    cand_positions = np.flatnonzero(sig[idx] & mat60)
    last_fire = -10**9
    for pos in cand_positions:
        i = int(idx[pos])
        if i - last_fire < dedup_gap:
            continue
        last_fire = i
        m60 = float(m60_arr[pos])
        r60 = float(r60_arr[pos])
        ok120 = bool(mat120[pos])
        m120 = float(m120_arr[pos]) if ok120 else np.nan
        r120 = float(r120_arr[pos]) if ok120 else np.nan
        events.append(
            {
                "symbol": symbol,
                "signal_date": dates[i],
                "exec_date": dates[i + 1],
                "entry_year": int(dates[i][:4]),
                "mature_60_date": dates[i + 60],
                "mature_120_date": dates[i + 120] if ok120 else None,
                "mdd_60d": m60,
                "ret_60d": r60,
                "mdd_120d": m120,
                "ret_120d": r120,
                "hit_60d_10": bool(m60 <= -0.10),
                "hit_120d_15": bool(m120 <= -0.15) if ok120 else None,
            }
        )

    b_m60 = m60_arr[mat60]
    b_r60 = r60_arr[mat60]
    b_m120 = m120_arr[mat120]
    b_r120 = r120_arr[mat120]
    base = {
        "n_days_60": int(len(b_m60)),
        "n_days_120": int(len(b_m120)),
        "base_hit60_10": float(np.mean(b_m60 <= -0.10)) if len(b_m60) else np.nan,
        "base_hit120_15": float(np.mean(b_m120 <= -0.15)) if len(b_m120) else np.nan,
        "base_avg_mdd60": float(np.mean(b_m60)) if len(b_m60) else np.nan,
        "base_avg_mdd120": float(np.mean(b_m120)) if len(b_m120) else np.nan,
        "base_avg_ret60": float(np.mean(b_r60)) if len(b_r60) else np.nan,
        "base_avg_ret120": float(np.mean(b_r120)) if len(b_r120) else np.nan,
    }
    return pd.DataFrame(events), base


def simulate_top_defense(
    feats: pd.DataFrame,
    alert_signal: np.ndarray,
    armed_signal: np.ndarray,
    *,
    cooldown: int = 15,
    reentry_mode: str = "ma20_cool",
    round_trip_cost: float = DEFAULT_ROUND_TRIP_COST,
    symbol: str = "",
    start_date: str | None = None,
    end_date: str | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Simulate a continuous T+1 Long-or-Cash Escape Defense portfolio.

    Starts invested in the evaluation window. On ``alert_signal[t]``:
      - Exits to cash at bar ``t + 1`` open (paying ``sell_cost``).
      - Re-enters at bar ``d + 1`` open (paying ``buy_cost``) once ``cooldown`` bars
        have passed AND the re-entry stabilization rule holds.
    Each cash-out episode is recorded as a defensive trade whose ``net_ret`` is the
    excess return saved by stepping aside vs staying invested, net of 0.3% round-trip cost!
    """
    sub = feats.copy()
    sub["_alert"] = np.asarray(alert_signal, dtype=bool)
    sub["_armed"] = np.asarray(armed_signal, dtype=bool)
    if start_date is not None:
        sub = sub[sub["date"] >= start_date]
    if end_date is not None:
        sub = sub[sub["date"] <= end_date]
    sub = sub.reset_index(drop=True)
    n = len(sub)
    if n < 3:
        return pd.DataFrame(), pd.DataFrame(columns=["date", "nav", "bh_nav", "invested"])

    dates = sub["date"].to_numpy(dtype="U10")
    o = sub["open"].to_numpy(dtype=np.float64)
    c = sub["close"].to_numpy(dtype=np.float64)
    ma20 = sub["ma20"].to_numpy(dtype=np.float64)
    ve = sub["vol_expansion"].to_numpy(dtype=np.float64)
    dd250 = sub["dd_250d"].to_numpy(dtype=np.float64)
    cooled = sub["omori_cooled"].to_numpy(dtype=bool)
    alert = sub["_alert"].to_numpy(dtype=bool)
    armed = sub["_armed"].to_numpy(dtype=bool)

    c_in = round_trip_cost * 0.5
    c_out = round_trip_cost - c_in

    nav = np.ones(n, dtype=np.float64)
    bh_nav = np.ones(n, dtype=np.float64)
    invested_hist = np.ones(n, dtype=bool)

    invested = True
    shares = 1.0 / c[0]
    cash = 0.0
    pending_action: str | None = None  # "exit" or "enter"
    exit_bar = -1
    exit_sig_bar = -1
    exit_px = 0.0
    episodes: list[dict[str, Any]] = []

    for t in range(n):
        if t > 0:
            bh_nav[t] = bh_nav[t - 1] * (c[t] / c[t - 1])

        # Execute pending T+1 switch at bar t open
        if pending_action == "exit" and invested:
            exit_px = o[t]
            cash = shares * exit_px * (1.0 - c_out)
            shares = 0.0
            invested = False
            exit_bar = t
            pending_action = None
        elif pending_action == "enter" and (not invested):
            reentry_px = o[t]
            shares = (cash * (1.0 - c_in)) / reentry_px
            cash = 0.0
            invested = True
            pending_action = None
            # Defensive excess return saved by stepping aside vs holding through [exit_bar..t]
            avoided_gross = exit_px / reentry_px - 1.0
            avoided_net = (exit_px / reentry_px) * (1.0 - c_out) * (1.0 - c_in) - 1.0
            window_min = float(np.min(c[exit_bar : t + 1]) / exit_px - 1.0)
            episodes.append(
                {
                    "symbol": symbol,
                    "signal_date": dates[exit_sig_bar],
                    "entry_date": dates[exit_bar],
                    "exit_date": dates[t],
                    "entry_year": int(dates[exit_sig_bar][:4]),
                    "bars": int(t - exit_bar),
                    "entry_px": round(exit_px, 4),
                    "exit_px": round(reentry_px, 4),
                    "gross_ret": float(avoided_gross),
                    "net_ret": float(avoided_net),
                    "max_dd_avoided": float(window_min),
                    "stopped": False,
                    "tp_hit": False,
                }
            )

        nav[t] = shares * c[t] if invested else cash
        invested_hist[t] = invested

        # Signal evaluation on bar t close for bar t+1 open execution
        if t + 1 < n:
            if invested and alert[t]:
                pending_action = "exit"
                exit_sig_bar = t
            elif (not invested) and (t - exit_bar >= cooldown):
                above_ma20 = np.isfinite(ma20[t]) and (c[t] >= ma20[t])
                vol_calm = (not np.isfinite(ve[t])) or (ve[t] <= 1.25)
                deep_cooled = np.isfinite(dd250[t]) and (dd250[t] <= -0.20) and cooled[t]
                if reentry_mode == "ma20":
                    should_reenter = (not alert[t]) and above_ma20
                else:
                    should_reenter = ((not armed[t]) and above_ma20 and vol_calm) or (deep_cooled and above_ma20)
                if should_reenter:
                    pending_action = "enter"

    # Close any open cash episode at end of evaluation window for accounting completeness
    if not invested and exit_bar >= 0 and n - 1 > exit_bar:
        reentry_px = c[-1]
        avoided_gross = exit_px / reentry_px - 1.0
        avoided_net = (exit_px / reentry_px) * (1.0 - c_out) * (1.0 - c_in) - 1.0
        window_min = float(np.min(c[exit_bar:]) / exit_px - 1.0)
        episodes.append(
            {
                "symbol": symbol,
                "signal_date": dates[exit_sig_bar],
                "entry_date": dates[exit_bar],
                "exit_date": dates[-1],
                "entry_year": int(dates[exit_sig_bar][:4]),
                "bars": int((n - 1) - exit_bar),
                "entry_px": round(exit_px, 4),
                "exit_px": round(reentry_px, 4),
                "gross_ret": float(avoided_gross),
                "net_ret": float(avoided_net),
                "max_dd_avoided": float(window_min),
                "stopped": False,
                "tp_hit": False,
            }
        )

    eq = pd.DataFrame({"date": dates, "nav": nav, "bh_nav": bh_nav, "invested": invested_hist})
    return pd.DataFrame(episodes), eq


# ---------------------------------------------------------------------------
# Portfolio aggregation helper (equal-weight daily equity curve across assets)
# ---------------------------------------------------------------------------


def build_equal_weight_portfolio(
    asset_equities: dict[str, pd.DataFrame],
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """Combine per-asset daily equity curves into an equal-weight daily portfolio NAV."""
    if not asset_equities:
        return pd.DataFrame(columns=["date", "nav", "bh_nav"])

    ret_frames: list[pd.Series] = []
    bh_frames: list[pd.Series] = []
    for sym, eq in sorted(asset_equities.items()):
        if eq is None or eq.empty:
            continue
        sub = eq.copy()
        if start_date is not None:
            sub = sub[sub["date"] >= start_date]
        if end_date is not None:
            sub = sub[sub["date"] <= end_date]
        if len(sub) < 2:
            continue
        sub = sub.drop_duplicates("date").set_index("date")
        r = sub["nav"].pct_change().fillna(0.0).rename(sym)
        br = sub["bh_nav"].pct_change().fillna(0.0).rename(sym)
        ret_frames.append(r)
        bh_frames.append(br)

    if not ret_frames:
        return pd.DataFrame(columns=["date", "nav", "bh_nav"])

    r_mat = pd.concat(ret_frames, axis=1).sort_index()
    br_mat = pd.concat(bh_frames, axis=1).sort_index()
    port_r = r_mat.mean(axis=1, skipna=True).fillna(0.0)
    bh_r = br_mat.mean(axis=1, skipna=True).fillna(0.0)
    nav = (1.0 + port_r).cumprod()
    bh_nav = (1.0 + bh_r).cumprod()
    return pd.DataFrame({"date": nav.index.astype(str), "nav": nav.to_numpy(), "bh_nav": bh_nav.to_numpy()})


# ---------------------------------------------------------------------------
# Walk-Forward Engine (Expanding / Rolling, Strict Train/Test Isolation)
# ---------------------------------------------------------------------------


def _score_trade_objective(trades: pd.DataFrame, min_trades: int = 8) -> float:
    """Regularized risk-adjusted training score (expectancy * sqrt(n) * PF penalty)."""
    if trades is None or len(trades) < min_trades:
        return -1e9
    m = summarize_trade_metrics(trades)
    exp = m.get("expectancy")
    pf = m.get("profit_factor")
    wr = m.get("win_rate")
    mdd = abs(m.get("trade_mdd") or 0.0)
    if exp is None or wr is None:
        return -1e9
    pf_capped = min(float(pf), 4.0) if pf is not None else 4.0
    # Smoothly rewards positive expectancy, profit factor, win rate, and shallow drawdown
    return float(exp * np.sqrt(min(len(trades), 120)) * (0.5 + 0.5 * pf_capped) - 0.15 * mdd)


def _score_top_objective(
    episodes: pd.DataFrame,
    port_eq: pd.DataFrame,
    events: pd.DataFrame,
    base_hit120: float,
    min_events: int = 4,
) -> float:
    """Training objective for Top Risk Defense: balances MDD reduction, Calmar & hit lift."""
    if port_eq is None or len(port_eq) < 60:
        return -1e9
    nav = port_eq["nav"].to_numpy(dtype=np.float64)
    bh = port_eq["bh_nav"].to_numpy(dtype=np.float64)
    years = max((len(nav) - 1) / DEFAULT_TRADING_DAYS_PER_YEAR, 1.0)
    cagr = (nav[-1] / nav[0]) ** (1.0 / years) - 1.0
    bh_cagr = (bh[-1] / bh[0]) ** (1.0 / years) - 1.0
    mdd = abs(compute_max_drawdown(nav))
    bh_mdd = abs(compute_max_drawdown(bh))
    mdd_saved = bh_mdd - mdd
    cagr_diff = cagr - bh_cagr

    ev_bonus = 0.0
    if events is not None and len(events) >= min_events and np.isfinite(base_hit120):
        valid120 = events["hit_120d_15"].dropna()
        if len(valid120) >= min_events:
            ev_bonus = 0.25 * (float(valid120.mean()) - base_hit120)
    elif events is None or len(events) < min_events:
        return -1e9

    return float(1.5 * mdd_saved + 1.0 * cagr_diff + ev_bonus)


def _year_range(
    feature_map: dict[str, pd.DataFrame],
    start_year: int | None,
    end_year: int | None,
    min_train_years: int,
) -> list[int]:
    all_years: set[int] = set()
    for df in feature_map.values():
        if len(df) >= 260:
            # Exclude initial 250-bar warmup year
            yrs = df["date"].iloc[250:].str[:4].astype(int).unique()
            all_years.update(int(y) for y in yrs)
    if not all_years:
        return []
    first_avail = min(all_years)
    last_avail = max(all_years)
    s_yr = max(first_avail + min_train_years, start_year) if start_year is not None else first_avail + min_train_years
    e_yr = min(last_avail, end_year) if end_year is not None else last_avail
    return list(range(s_yr, e_yr + 1))


def _walk_forward_long_generic(
    strategy_name: str,
    feature_map: dict[str, pd.DataFrame],
    signal_fn: Callable[[pd.DataFrame, dict[str, Any]], np.ndarray],
    param_grid: list[dict[str, Any]],
    cfg_builder: Callable[[dict[str, Any], float | None], TradeConfig],
    *,
    limit_pct_map: dict[str, float | None] | None = None,
    mode: str = "expanding",
    min_train_years: int = 5,
    rolling_years: int = 6,
    oos_start_year: int | None = None,
    oos_end_year: int | None = None,
    min_train_trades: int = 8,
    fixed_horizons: tuple[int, ...] | None = None,
) -> WalkForwardResult:
    """Generic expanding/rolling Walk-Forward engine for long trade strategies."""
    oos_years = _year_range(feature_map, oos_start_year, oos_end_year, min_train_years)
    if not oos_years:
        raise ValueError("Insufficient history for Walk-Forward split")

    limit_pct_map = limit_pct_map or {}
    default_params = dict(param_grid[0])

    # Precompute signals per (symbol, grid_idx) ONCE because features & signals are 100% causal!
    cached_signals: dict[tuple[str, int], np.ndarray] = {}
    for sym, feats in feature_map.items():
        for g_idx, params in enumerate(param_grid):
            cached_signals[(sym, g_idx)] = np.asarray(signal_fn(feats, params), dtype=bool)

    # Precompute full causal trade ledgers ONCE per (symbol, grid_idx).
    # In expanding mode, because simulate_long_trades is strictly causal forward from t=0,
    # filtering full_trades by exit_date <= train_end is bit-identical to truncating & re-running!
    full_trades_cache: dict[tuple[str, int], pd.DataFrame] = {}
    if len(param_grid) > 1:
        for sym, feats in feature_map.items():
            lim = limit_pct_map.get(sym)
            for g_idx, params in enumerate(param_grid):
                cfg = cfg_builder(params, lim)
                t_df, _ = simulate_long_trades(feats, cached_signals[(sym, g_idx)], cfg, symbol=sym)
                full_trades_cache[(sym, g_idx)] = t_df

    selected_by_year: dict[str, dict[str, Any]] = {}
    selected_idx_by_year: dict[int, int] = {}

    for yr in oos_years:
        train_end = f"{yr - 1}-12-31"
        train_start = f"{yr - rolling_years}-01-01" if mode == "rolling" else None

        if len(param_grid) == 1:
            best_idx = 0
        else:
            best_idx = 0
            best_score = -1e9
            for g_idx, params in enumerate(param_grid):
                tr_parts: list[pd.DataFrame] = []
                if mode == "expanding":
                    for sym in feature_map:
                        t_full = full_trades_cache[(sym, g_idx)]
                        if not t_full.empty:
                            sub = t_full[t_full["exit_date"] <= train_end]
                            if not sub.empty:
                                tr_parts.append(sub)
                else:
                    for sym, feats in feature_map.items():
                        dcol = feats["date"]
                        mask_train = (dcol <= train_end) if train_start is None else ((dcol >= train_start) & (dcol <= train_end))
                        if not mask_train.any():
                            continue
                        f_tr = feats.loc[mask_train].reset_index(drop=True)
                        sig_tr = cached_signals[(sym, g_idx)][mask_train.to_numpy()]
                        cfg = cfg_builder(params, limit_pct_map.get(sym))
                        t_df, _ = simulate_long_trades(
                            f_tr,
                            sig_tr,
                            cfg,
                            symbol=sym,
                            signal_start_date=train_start,
                            signal_end_date=train_end,
                            max_exit_date=train_end,
                        )
                        if not t_df.empty:
                            tr_parts.append(t_df)
                pooled = pd.concat(tr_parts, ignore_index=True) if tr_parts else pd.DataFrame()
                score = _score_trade_objective(pooled, min_trades=min_train_trades)
                if score > best_score:
                    best_score = score
                    best_idx = g_idx

        selected_idx_by_year[yr] = best_idx
        selected_by_year[str(yr)] = dict(param_grid[best_idx])

    # Fit latest recommended parameters on full available history (for live website feed-back)
    latest_best_idx = 0
    if len(param_grid) > 1:
        best_full = -1e9
        for g_idx in range(len(param_grid)):
            tr_parts = [full_trades_cache[(sym, g_idx)] for sym in feature_map if not full_trades_cache[(sym, g_idx)].empty]
            pooled = pd.concat(tr_parts, ignore_index=True) if tr_parts else pd.DataFrame()
            sc = _score_trade_objective(pooled, min_trades=min_train_trades)
            if sc > best_full:
                best_full = sc
                latest_best_idx = g_idx
    latest_recommended = dict(param_grid[latest_best_idx])

    # Stitched Out-Of-Sample Evaluation: on each OOS year Y, ONLY the frozen signal & cfg
    # chosen strictly from <= (Y-1)-12-31 is active!
    oos_start = f"{oos_years[0]}-01-01"
    oos_end = f"{oos_years[-1]}-12-31"
    all_oos_trades: list[pd.DataFrame] = []
    asset_equities: dict[str, pd.DataFrame] = {}
    per_asset_metrics: dict[str, dict[str, Any]] = {}
    horizon_frames: list[pd.DataFrame] = []

    for sym, feats in sorted(feature_map.items()):
        dates = feats["date"].to_numpy(dtype="U10")
        years_arr = np.array([int(d[:4]) for d in dates], dtype=int)

        # Stitch daily OOS entry signal cleanly by calendar year using each year's frozen params
        stitched_sig = np.zeros(len(feats), dtype=bool)
        for yr in oos_years:
            g_idx = selected_idx_by_year[yr]
            yr_mask = years_arr == yr
            stitched_sig[yr_mask] = cached_signals[(sym, g_idx)][yr_mask]

        # Simulate year-by-year stitched trades with each year's frozen trade config (stop/tp/hold)
        # while tracking exact continuous daily NAV across the full OOS span!
        sym_trades, sym_eq = _simulate_stitched_oos_long(
            feats=feats,
            stitched_sig=stitched_sig,
            oos_years=oos_years,
            selected_by_year=selected_by_year,
            cfg_builder=cfg_builder,
            limit_pct=limit_pct_map.get(sym),
            symbol=sym,
        )
        if not sym_trades.empty:
            all_oos_trades.append(sym_trades)
        sym_eq_oos = sym_eq[(sym_eq["date"] >= oos_start) & (sym_eq["date"] <= oos_end)].reset_index(drop=True)
        if not sym_eq_oos.empty:
            # Rebase OOS curve to 1.0 at start of OOS period
            sym_eq_oos["nav"] = sym_eq_oos["nav"] / sym_eq_oos["nav"].iloc[0]
            sym_eq_oos["bh_nav"] = sym_eq_oos["bh_nav"] / sym_eq_oos["bh_nav"].iloc[0]
            asset_equities[sym] = sym_eq_oos
            per_asset_metrics[sym] = summarize_trade_metrics(
                sym_trades,
                daily_nav=sym_eq_oos["nav"].to_numpy(),
                bh_nav=sym_eq_oos["bh_nav"].to_numpy(),
            )
        else:
            per_asset_metrics[sym] = summarize_trade_metrics(sym_trades)

        if fixed_horizons is not None:
            hf = evaluate_fixed_horizons(
                feats,
                stitched_sig,
                horizons=fixed_horizons,
                dedup_gap=20,
                round_trip_cost=DEFAULT_ROUND_TRIP_COST,
                symbol=sym,
                start_date=oos_start,
                end_date=oos_end,
            )
            if not hf.empty:
                horizon_frames.append(hf)

    trades_df = pd.concat(all_oos_trades, ignore_index=True) if all_oos_trades else pd.DataFrame()
    if not trades_df.empty:
        trades_df = trades_df.sort_values(["signal_date", "symbol"]).reset_index(drop=True)

    port_eq = build_equal_weight_portfolio(asset_equities, start_date=oos_start, end_date=oos_end)
    oos_metrics = summarize_trade_metrics(
        trades_df,
        daily_nav=port_eq["nav"].to_numpy() if not port_eq.empty else None,
        bh_nav=port_eq["bh_nav"].to_numpy() if not port_eq.empty else None,
    )

    year_by_year: dict[str, dict[str, Any]] = {}
    for yr in oos_years:
        sub_tr = trades_df[trades_df["entry_year"] == yr] if not trades_df.empty else pd.DataFrame()
        sub_eq = port_eq[port_eq["date"].str.startswith(f"{yr}-")] if not port_eq.empty else pd.DataFrame()
        year_by_year[str(yr)] = summarize_trade_metrics(
            sub_tr,
            daily_nav=sub_eq["nav"].to_numpy() if len(sub_eq) > 1 else None,
            bh_nav=sub_eq["bh_nav"].to_numpy() if len(sub_eq) > 1 else None,
        )

    event_summary: dict[str, Any] = {}
    h_all = pd.DataFrame()
    if fixed_horizons is not None:
        h_all = pd.concat(horizon_frames, ignore_index=True) if horizon_frames else pd.DataFrame()
        if not h_all.empty:
            h_all = h_all.sort_values(["signal_date", "symbol"]).reset_index(drop=True)
        event_summary["horizons"] = {}
        for h_days in fixed_horizons:
            col_r = f"ret_{h_days}d"
            col_m = f"mdd_{h_days}d"
            if h_all.empty or col_r not in h_all:
                event_summary["horizons"][f"{h_days}d"] = {"n": 0}
                continue
            valid = h_all[h_all[col_r].notna()]
            r = valid[col_r].to_numpy(dtype=np.float64)
            m = valid[col_m].to_numpy(dtype=np.float64)
            wins = r[r > 0]
            losses = r[r <= 0]
            pr = float(wins.mean() / abs(losses.mean())) if len(wins) and len(losses) else None
            event_summary["horizons"][f"{h_days}d"] = {
                "n": int(len(r)),
                "win_rate": round(float((r > 0).mean()), 4) if len(r) else None,
                "avg_ret": round(float(r.mean()), 5) if len(r) else None,
                "median_ret": round(float(np.median(r)), 5) if len(r) else None,
                "payoff_ratio": round(pr, 3) if pr is not None else None,
                "med_mdd": round(float(np.median(m)), 4) if len(m) else None,
                "worst_mdd": round(float(np.min(m)), 4) if len(m) else None,
            }

    return WalkForwardResult(
        strategy_name=strategy_name,
        mode=mode,
        oos_metrics=oos_metrics,
        year_by_year=year_by_year,
        per_asset=per_asset_metrics,
        selected_params_by_year=selected_by_year,
        trades=trades_df,
        daily_equity=port_eq,
        event_summary=event_summary,
        latest_recommended_params=latest_recommended or default_params,
        horizon_events=h_all,
    )


def _simulate_stitched_oos_long(
    feats: pd.DataFrame,
    stitched_sig: np.ndarray,
    oos_years: list[int],
    selected_by_year: dict[str, dict[str, Any]],
    cfg_builder: Callable[[dict[str, Any], float | None], TradeConfig],
    limit_pct: float | None,
    symbol: str,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Continuous stitched OOS T+1 simulator that switches trade cfg strictly by entry year."""
    n = len(feats)
    dates = feats["date"].to_numpy(dtype="U10")
    o = feats["open"].to_numpy(dtype=np.float64)
    h = feats["high"].to_numpy(dtype=np.float64)
    c = feats["close"].to_numpy(dtype=np.float64)
    atr = feats["atr14"].to_numpy(dtype=np.float64)
    prev_l20 = feats["prev_low_20"].to_numpy(dtype=np.float64)
    oos_year_set = set(oos_years)

    nav = np.ones(n, dtype=np.float64)
    bh_nav = np.ones(n, dtype=np.float64)
    for t in range(1, n):
        bh_nav[t] = bh_nav[t - 1] * (c[t] / c[t - 1])

    trades: list[dict[str, Any]] = []
    cash = 1.0
    shares = 0.0
    in_pos = False
    entry_idx = -1
    sig_idx = -1
    entry_open = 0.0
    entry_nav_before = 1.0
    active_stop: float | None = None
    target_px: float | None = None
    active_cfg: TradeConfig = cfg_builder(selected_by_year[str(oos_years[0])], limit_pct)
    tp_hit = False
    pending_entry_from = -1
    pending_cfg: TradeConfig | None = None
    pending_stop_exit = False
    cooldown_until = -1
    max_exit_bar = -1
    trade_min_close = np.inf
    trade_max_close = -np.inf

    for t in range(n):
        c_in = active_cfg.round_trip_cost * 0.5
        c_out = active_cfg.round_trip_cost - c_in

        if in_pos and pending_stop_exit:
            can_sell = True
            if active_cfg.limit_pct is not None and t > 0:
                can_sell = o[t] > c[t - 1] * (1.0 - active_cfg.limit_pct) + 1e-6
            if can_sell:
                exit_px = o[t]
                cash += shares * exit_px * (1.0 - c_out)
                net_ret = cash / entry_nav_before - 1.0
                gross_ret = (net_ret + 1.0) / ((1.0 - c_in) * (1.0 - c_out)) - 1.0
                trades.append(
                    {
                        "symbol": symbol,
                        "signal_date": dates[sig_idx],
                        "entry_date": dates[entry_idx],
                        "exit_date": dates[t],
                        "entry_year": int(dates[sig_idx][:4]),
                        "bars": int(t - entry_idx),
                        "entry_px": round(entry_open, 4),
                        "exit_px": round(exit_px, 4),
                        "gross_ret": float(gross_ret),
                        "net_ret": float(net_ret),
                        "stopped": True,
                        "tp_hit": bool(tp_hit),
                        "exit_reason": "stop_loss",
                        "intra_mdd": float(trade_min_close / entry_open - 1.0),
                        "intra_mfe": float(trade_max_close / entry_open - 1.0),
                    }
                )
                shares = 0.0
                in_pos = False
                pending_stop_exit = False
                cooldown_until = t + active_cfg.cooldown_bars

        if (not in_pos) and pending_entry_from >= 0 and pending_cfg is not None:
            i = pending_entry_from
            cfg_use = pending_cfg
            pending_entry_from = -1
            pending_cfg = None
            can_buy = True
            if cfg_use.limit_pct is not None and t > 0:
                can_buy = o[t] < c[t - 1] * (1.0 + cfg_use.limit_pct) - 1e-6
            if cfg_use.max_open_gap is not None and t > 0:
                can_buy = can_buy and ((o[t] / c[t - 1] - 1.0) <= cfg_use.max_open_gap)
            if can_buy and t + 1 < n:
                active_cfg = cfg_use
                c_in = active_cfg.round_trip_cost * 0.5
                c_out = active_cfg.round_trip_cost - c_in
                entry_open = o[t]
                entry_nav_before = cash
                shares = (cash * (1.0 - c_in)) / entry_open
                cash = 0.0
                in_pos = True
                entry_idx = t
                sig_idx = i
                tp_hit = False
                pending_stop_exit = False
                max_exit_bar = min(i + active_cfg.max_hold, n - 1)
                trade_min_close = c[t]
                trade_max_close = c[t]

                atr_i = atr[i] if np.isfinite(atr[i]) and atr[i] > 0 else entry_open * 0.025
                if active_cfg.stop_atr_mult is not None:
                    atr_stop = entry_open - active_cfg.stop_atr_mult * atr_i
                    if active_cfg.use_struct_stop and np.isfinite(prev_l20[i]) and prev_l20[i] < entry_open:
                        active_stop = min(max(atr_stop, prev_l20[i] * 0.995), entry_open - 0.8 * atr_i)
                    else:
                        active_stop = atr_stop
                else:
                    active_stop = None
                target_px = entry_open + active_cfg.tp_atr_mult * atr_i if active_cfg.tp_atr_mult is not None else None

        if in_pos:
            trade_min_close = min(trade_min_close, c[t])
            trade_max_close = max(trade_max_close, c[t])
            if (
                t > entry_idx
                and (not tp_hit)
                and (target_px is not None)
                and (active_cfg.tp_fraction > 0.0)
                and (h[t] >= target_px)
            ):
                fill_px = max(o[t], target_px)
                sell_shares = shares * active_cfg.tp_fraction
                cash += sell_shares * fill_px * (1.0 - c_out)
                shares -= sell_shares
                tp_hit = True
                if active_cfg.trail_breakeven_after_tp and active_stop is not None:
                    active_stop = max(active_stop, entry_open)

            if t >= max_exit_bar and t > entry_idx:
                exit_px = c[t]
                cash += shares * exit_px * (1.0 - c_out)
                net_ret = cash / entry_nav_before - 1.0
                gross_ret = (net_ret + 1.0) / ((1.0 - c_in) * (1.0 - c_out)) - 1.0
                trades.append(
                    {
                        "symbol": symbol,
                        "signal_date": dates[sig_idx],
                        "entry_date": dates[entry_idx],
                        "exit_date": dates[t],
                        "entry_year": int(dates[sig_idx][:4]),
                        "bars": int(t - entry_idx),
                        "entry_px": round(entry_open, 4),
                        "exit_px": round(exit_px, 4),
                        "gross_ret": float(gross_ret),
                        "net_ret": float(net_ret),
                        "stopped": False,
                        "tp_hit": bool(tp_hit),
                        "exit_reason": "time_exit",
                        "intra_mdd": float(trade_min_close / entry_open - 1.0),
                        "intra_mfe": float(trade_max_close / entry_open - 1.0),
                    }
                )
                shares = 0.0
                in_pos = False
                pending_stop_exit = False
                cooldown_until = t + active_cfg.cooldown_bars
            elif active_stop is not None and c[t] < active_stop and t + 1 < n:
                pending_stop_exit = True

        nav[t] = cash + shares * c[t]

        if (not in_pos) and t > cooldown_until and t + 2 < n and stitched_sig[t]:
            yr = int(dates[t][:4])
            if yr in oos_year_set:
                pending_entry_from = t
                pending_cfg = cfg_builder(selected_by_year[str(yr)], limit_pct)

    return pd.DataFrame(trades), pd.DataFrame({"date": dates, "nav": nav, "bh_nav": bh_nav})


# ---------------------------------------------------------------------------
# Public Walk-Forward Validators for the Three Resonance Strategies
# ---------------------------------------------------------------------------


def walk_forward_top_strategy(
    feature_map: dict[str, pd.DataFrame],
    *,
    variant: str = "resonance_full",
    mode: str = "expanding",
    min_train_years: int = 5,
    rolling_years: int = 6,
    oos_start_year: int | None = None,
    oos_end_year: int | None = None,
    round_trip_cost: float = DEFAULT_ROUND_TRIP_COST,
) -> WalkForwardResult:
    """Walk-Forward validator for Strategy 1: Top Risk / Escape Defense (逃顶风控).

    Variants:
      - ``baseline_dist``: Single-factor dist_ma120 threshold
      - ``baseline_vol``: Single-factor volatility expansion spike
      - ``resonance_ohlcv``: OHLCV-only Two-Layer overextension + acceleration + structural break
      - ``resonance_full``: Full Two-Layer + PIT valuation + overextension + structural break
    """
    variant_map: dict[str, tuple[Callable[[pd.DataFrame, dict[str, Any]], tuple[np.ndarray, np.ndarray]], list[dict[str, Any]]]] = {
        "baseline_dist": (signal_top_baseline_dist, TOP_BASELINE_DIST_GRID),
        "baseline_vol": (signal_top_baseline_vol, TOP_BASELINE_VOL_GRID),
        "resonance_ohlcv": (signal_top_resonance_ohlcv, TOP_OHLCV_GRID),
        "resonance_full": (signal_top_resonance_full, TOP_RESONANCE_GRID),
    }
    if variant not in variant_map:
        raise ValueError(f"Unknown top strategy variant: {variant}")
    sig_fn, param_grid = variant_map[variant]

    oos_years = _year_range(feature_map, oos_start_year, oos_end_year, min_train_years)
    if not oos_years:
        raise ValueError("Insufficient history for Top Risk Walk-Forward split")

    cached: dict[tuple[str, int], tuple[np.ndarray, np.ndarray]] = {}
    for sym, feats in feature_map.items():
        for g_idx, params in enumerate(param_grid):
            cached[(sym, g_idx)] = sig_fn(feats, params)

    # Precompute causal full-series simulations ONCE per (sym, g_idx) for fast expanding mode
    full_top_cache: dict[tuple[str, int], tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict[str, float]]] = {}
    full_port_by_g: dict[int, pd.DataFrame] = {}
    for g_idx, params in enumerate(param_grid):
        eq_map_full: dict[str, pd.DataFrame] = {}
        for sym, feats in feature_map.items():
            a_all, ar_all = cached[(sym, g_idx)]
            ep, eq = simulate_top_defense(
                feats,
                a_all,
                ar_all,
                cooldown=int(params.get("cooldown", 15)),
                reentry_mode=str(params.get("reentry_mode", "ma20_cool")),
                round_trip_cost=round_trip_cost,
                symbol=sym,
            )
            ev, b = evaluate_top_events(feats, a_all, dedup_gap=20, symbol=sym)
            full_top_cache[(sym, g_idx)] = (ep, eq, ev, b)
            if not eq.empty:
                eq_map_full[sym] = eq
        full_port_by_g[g_idx] = build_equal_weight_portfolio(eq_map_full)

    # Precompute daily mature 120d base-hit indicator per asset (causal cutoff at mature_120_date <= train_end)
    base_hit120_dates: list[tuple[np.ndarray, np.ndarray]] = []
    for _sym, feats in feature_map.items():
        dates_s = feats["date"].to_numpy(dtype="U10")
        o_s = feats["open"].to_numpy(dtype=np.float64)
        c_s = feats["close"].to_numpy(dtype=np.float64)
        n_s = len(feats)
        if n_s > 371:
            idx_s = np.arange(250, n_s - 120)
            min120_s = np.min(np.lib.stride_tricks.sliding_window_view(c_s[1:], 120), axis=1)[idx_s]
            m120_s = min120_s / o_s[idx_s + 1] - 1.0
            base_hit120_dates.append((dates_s[idx_s + 120], m120_s <= -0.15))

    selected_by_year: dict[str, dict[str, Any]] = {}
    selected_idx_by_year: dict[int, int] = {}

    for yr in oos_years:
        train_end = f"{yr - 1}-12-31"
        train_start = f"{yr - rolling_years}-01-01" if mode == "rolling" else None
        best_idx = 0
        best_score = -1e9

        if mode == "expanding":
            b_rates = [
                float(flags[mdates <= train_end].mean())
                for mdates, flags in base_hit120_dates
                if (mdates <= train_end).any()
            ]
            b_hit_exp = float(np.mean(b_rates)) if b_rates else np.nan
            for g_idx in range(len(param_grid)):
                port_tr = full_port_by_g[g_idx]
                port_tr = port_tr[port_tr["date"] <= train_end]
                ep_parts = []
                ev_parts = []
                for sym in feature_map:
                    ep_f, _, ev_f, _ = full_top_cache[(sym, g_idx)]
                    if not ep_f.empty:
                        sub_ep = ep_f[ep_f["exit_date"] <= train_end]
                        if not sub_ep.empty:
                            ep_parts.append(sub_ep)
                    if not ev_f.empty:
                        sub_ev = ev_f[ev_f["mature_120_date"].notna() & (ev_f["mature_120_date"] <= train_end)]
                        if not sub_ev.empty:
                            ev_parts.append(sub_ev)
                ep_all = pd.concat(ep_parts, ignore_index=True) if ep_parts else pd.DataFrame()
                ev_all = pd.concat(ev_parts, ignore_index=True) if ev_parts else pd.DataFrame()
                sc = _score_top_objective(ep_all, port_tr, ev_all, b_hit_exp, min_events=4)
                if sc > best_score:
                    best_score = sc
                    best_idx = g_idx
        else:
            for g_idx, params in enumerate(param_grid):
                ep_parts = []
                ev_parts = []
                eq_map: dict[str, pd.DataFrame] = {}
                base_hits: list[float] = []
                for sym, feats in feature_map.items():
                    dcol = feats["date"]
                    mask_tr = (dcol <= train_end) if train_start is None else ((dcol >= train_start) & (dcol <= train_end))
                    if mask_tr.sum() < 260:
                        continue
                    f_tr = feats.loc[mask_tr].reset_index(drop=True)
                    a_full, ar_full = cached[(sym, g_idx)]
                    m_np = mask_tr.to_numpy()
                    a_tr = a_full[m_np]
                    ar_tr = ar_full[m_np]
                    ep, eq = simulate_top_defense(
                        f_tr,
                        a_tr,
                        ar_tr,
                        cooldown=int(params.get("cooldown", 15)),
                        reentry_mode=str(params.get("reentry_mode", "ma20_cool")),
                        round_trip_cost=round_trip_cost,
                        symbol=sym,
                        start_date=train_start,
                        end_date=train_end,
                    )
                    if not ep.empty:
                        ep_parts.append(ep)
                    if not eq.empty:
                        eq_map[sym] = eq
                    ev, b = evaluate_top_events(
                        f_tr,
                        a_tr,
                        dedup_gap=20,
                        symbol=sym,
                        start_date=train_start,
                        end_date=train_end,
                        max_mature_date=train_end,
                        warmup_bars=0 if train_start is not None else 250,
                    )
                    if not ev.empty:
                        ev_parts.append(ev)
                    if np.isfinite(b["base_hit120_15"]):
                        base_hits.append(b["base_hit120_15"])
                port_tr = build_equal_weight_portfolio(eq_map)
                ep_all = pd.concat(ep_parts, ignore_index=True) if ep_parts else pd.DataFrame()
                ev_all = pd.concat(ev_parts, ignore_index=True) if ev_parts else pd.DataFrame()
                b_hit = float(np.mean(base_hits)) if base_hits else np.nan
                sc = _score_top_objective(ep_all, port_tr, ev_all, b_hit, min_events=4)
                if sc > best_score:
                    best_score = sc
                    best_idx = g_idx

        selected_idx_by_year[yr] = best_idx
        selected_by_year[str(yr)] = dict(param_grid[best_idx])

    # Latest recommended parameters fitted on full history
    latest_best_idx = 0
    best_full = -1e9
    for g_idx in range(len(param_grid)):
        ep_parts = [full_top_cache[(sym, g_idx)][0] for sym in feature_map if not full_top_cache[(sym, g_idx)][0].empty]
        ev_parts = [full_top_cache[(sym, g_idx)][2] for sym in feature_map if not full_top_cache[(sym, g_idx)][2].empty]
        base_hits = [
            full_top_cache[(sym, g_idx)][3]["base_hit120_15"]
            for sym in feature_map
            if np.isfinite(full_top_cache[(sym, g_idx)][3]["base_hit120_15"])
        ]
        sc = _score_top_objective(
            pd.concat(ep_parts, ignore_index=True) if ep_parts else pd.DataFrame(),
            full_port_by_g[g_idx],
            pd.concat(ev_parts, ignore_index=True) if ev_parts else pd.DataFrame(),
            float(np.mean(base_hits)) if base_hits else np.nan,
            min_events=4,
        )
        if sc > best_full:
            best_full = sc
            latest_best_idx = g_idx
    latest_recommended = dict(param_grid[latest_best_idx])

    # Stitched OOS Evaluation across [oos_years[0]..oos_years[-1]]
    oos_start = f"{oos_years[0]}-01-01"
    oos_end = f"{oos_years[-1]}-12-31"
    all_episodes: list[pd.DataFrame] = []
    all_events: list[pd.DataFrame] = []
    asset_equities: dict[str, pd.DataFrame] = {}
    per_asset_metrics: dict[str, dict[str, Any]] = {}
    base_rows_60: list[float] = []
    base_rows_120: list[float] = []
    base_mdd60_list: list[float] = []
    base_mdd120_list: list[float] = []
    base_ret120_list: list[float] = []

    for sym, feats in sorted(feature_map.items()):
        dates = feats["date"].to_numpy(dtype="U10")
        years_arr = np.array([int(d[:4]) for d in dates], dtype=int)
        stitched_alert = np.zeros(len(feats), dtype=bool)
        stitched_armed = np.zeros(len(feats), dtype=bool)
        for yr in oos_years:
            g_idx = selected_idx_by_year[yr]
            a_arr, ar_arr = cached[(sym, g_idx)]
            m = years_arr == yr
            stitched_alert[m] = a_arr[m]
            stitched_armed[m] = ar_arr[m]

        ep, eq = simulate_top_defense(
            feats,
            stitched_alert,
            stitched_armed,
            cooldown=int(param_grid[0].get("cooldown", 15)),
            reentry_mode=str(param_grid[0].get("reentry_mode", "ma20_cool")),
            round_trip_cost=round_trip_cost,
            symbol=sym,
            start_date=oos_start,
            end_date=oos_end,
        )
        if not ep.empty:
            all_episodes.append(ep)
        if not eq.empty:
            asset_equities[sym] = eq
            m_asset = summarize_trade_metrics(
                ep,
                daily_nav=eq["nav"].to_numpy(),
                bh_nav=eq["bh_nav"].to_numpy(),
            )
            m_asset["exposure"] = round(float(eq["invested"].mean()), 4)
            m_asset["mdd_cut"] = round(
                abs(m_asset.get("bh_max_drawdown") or 0.0) - abs(m_asset.get("max_drawdown") or 0.0),
                4,
            )
            per_asset_metrics[sym] = m_asset
        else:
            per_asset_metrics[sym] = summarize_trade_metrics(ep)

        ev, b = evaluate_top_events(
            feats,
            stitched_alert,
            dedup_gap=20,
            symbol=sym,
            start_date=oos_start,
            end_date=oos_end,
        )
        if not ev.empty:
            all_events.append(ev)
        if b["n_days_60"] > 0:
            base_rows_60.append(b["base_hit60_10"])
            base_mdd60_list.append(b["base_avg_mdd60"])
        if b["n_days_120"] > 0:
            base_rows_120.append(b["base_hit120_15"])
            base_mdd120_list.append(b["base_avg_mdd120"])
            base_ret120_list.append(b["base_avg_ret120"])

    ep_df = pd.concat(all_episodes, ignore_index=True) if all_episodes else pd.DataFrame()
    if not ep_df.empty:
        ep_df = ep_df.sort_values(["signal_date", "symbol"]).reset_index(drop=True)
    ev_df = pd.concat(all_events, ignore_index=True) if all_events else pd.DataFrame()
    if not ev_df.empty:
        ev_df = ev_df.sort_values(["signal_date", "symbol"]).reset_index(drop=True)
    port_eq = build_equal_weight_portfolio(asset_equities, start_date=oos_start, end_date=oos_end)

    oos_metrics = summarize_trade_metrics(
        ep_df,
        daily_nav=port_eq["nav"].to_numpy() if not port_eq.empty else None,
        bh_nav=port_eq["bh_nav"].to_numpy() if not port_eq.empty else None,
    )
    if asset_equities:
        oos_metrics["avg_exposure"] = round(
            float(np.mean([eq["invested"].mean() for eq in asset_equities.values()])),
            4,
        )
    oos_metrics["mdd_cut"] = round(
        abs(oos_metrics.get("bh_max_drawdown") or 0.0) - abs(oos_metrics.get("max_drawdown") or 0.0),
        4,
    )

    # Event-study summary (H=60d and H=120d top-zone hit rate & drawdown avoided)
    base_hit60 = float(np.mean(base_rows_60)) if base_rows_60 else None
    base_hit120 = float(np.mean(base_rows_120)) if base_rows_120 else None
    base_mdd60 = float(np.mean(base_mdd60_list)) if base_mdd60_list else None
    base_mdd120 = float(np.mean(base_mdd120_list)) if base_mdd120_list else None
    base_ret120 = float(np.mean(base_ret120_list)) if base_ret120_list else None

    if not ev_df.empty:
        valid120 = ev_df[ev_df["mdd_120d"].notna()]
        hit60 = float(ev_df["hit_60d_10"].mean())
        hit120 = float(valid120["hit_120d_15"].mean()) if len(valid120) else None
        avg_m60 = float(ev_df["mdd_60d"].mean())
        avg_m120 = float(valid120["mdd_120d"].mean()) if len(valid120) else None
        avg_r60 = float(ev_df["ret_60d"].mean())
        avg_r120 = float(valid120["ret_120d"].mean()) if len(valid120) else None
    else:
        hit60 = hit120 = avg_m60 = avg_m120 = avg_r60 = avg_r120 = None

    event_summary = {
        "n_alerts_60d": int(len(ev_df)),
        "n_alerts_120d": int(ev_df["mdd_120d"].notna().sum()) if not ev_df.empty else 0,
        "hit60_mdd10": round(hit60, 4) if hit60 is not None else None,
        "base_hit60_mdd10": round(base_hit60, 4) if base_hit60 is not None else None,
        "lift60": round(hit60 - base_hit60, 4) if hit60 is not None and base_hit60 is not None else None,
        "hit120_mdd15": round(hit120, 4) if hit120 is not None else None,
        "base_hit120_mdd15": round(base_hit120, 4) if base_hit120 is not None else None,
        "lift120": round(hit120 - base_hit120, 4) if hit120 is not None and base_hit120 is not None else None,
        "avg_mdd60": round(avg_m60, 4) if avg_m60 is not None else None,
        "base_avg_mdd60": round(base_mdd60, 4) if base_mdd60 is not None else None,
        "avg_mdd120": round(avg_m120, 4) if avg_m120 is not None else None,
        "base_avg_mdd120": round(base_mdd120, 4) if base_mdd120 is not None else None,
        "extra_dd_avoided_120d": round(base_mdd120 - avg_m120, 4) if avg_m120 is not None and base_mdd120 is not None else None,
        "avg_ret60": round(avg_r60, 4) if avg_r60 is not None else None,
        "avg_ret120": round(avg_r120, 4) if avg_r120 is not None else None,
        "base_avg_ret120": round(base_ret120, 4) if base_ret120 is not None else None,
    }

    year_by_year: dict[str, dict[str, Any]] = {}
    for yr in oos_years:
        sub_ep = ep_df[ep_df["entry_year"] == yr] if not ep_df.empty else pd.DataFrame()
        sub_eq = port_eq[port_eq["date"].str.startswith(f"{yr}-")] if not port_eq.empty else pd.DataFrame()
        ym = summarize_trade_metrics(
            sub_ep,
            daily_nav=sub_eq["nav"].to_numpy() if len(sub_eq) > 1 else None,
            bh_nav=sub_eq["bh_nav"].to_numpy() if len(sub_eq) > 1 else None,
        )
        ym["mdd_cut"] = round(
            abs(ym.get("bh_max_drawdown") or 0.0) - abs(ym.get("max_drawdown") or 0.0),
            4,
        )
        year_by_year[str(yr)] = ym

    return WalkForwardResult(
        strategy_name=f"top_{variant}",
        mode=mode,
        oos_metrics=oos_metrics,
        year_by_year=year_by_year,
        per_asset=per_asset_metrics,
        selected_params_by_year=selected_by_year,
        trades=ep_df,
        daily_equity=port_eq,
        event_summary=event_summary,
        latest_recommended_params=latest_recommended,
        horizon_events=ev_df,
    )


def walk_forward_bottom_strategy(
    feature_map: dict[str, pd.DataFrame],
    *,
    variant: str = "resonance_full",
    limit_pct_map: dict[str, float | None] | None = None,
    mode: str = "expanding",
    min_train_years: int = 5,
    rolling_years: int = 6,
    oos_start_year: int | None = None,
    oos_end_year: int | None = None,
    round_trip_cost: float = DEFAULT_ROUND_TRIP_COST,
) -> WalkForwardResult:
    """Walk-Forward validator for Strategy 2A: Bottom / Dip Resonance (抄底观察, OHLCV)."""
    variant_map: dict[str, tuple[Callable[[pd.DataFrame, dict[str, Any]], np.ndarray], list[dict[str, Any]]]] = {
        "baseline_dd": (signal_bottom_baseline_dd, BOTTOM_BASELINE_DD_GRID),
        "baseline_ma20": (signal_bottom_baseline_ma20, BOTTOM_BASELINE_MA20_GRID),
        "resonance_ohlcv": (signal_bottom_resonance_ohlcv, BOTTOM_OHLCV_GRID),
        "resonance_full": (signal_bottom_resonance_full, BOTTOM_RESONANCE_GRID),
    }
    if variant not in variant_map:
        raise ValueError(f"Unknown bottom strategy variant: {variant}")
    sig_fn, grid = variant_map[variant]

    def cfg_builder(params: dict[str, Any], lim: float | None) -> TradeConfig:
        return TradeConfig(
            max_hold=int(params.get("max_hold", 60)),
            round_trip_cost=round_trip_cost,
            stop_atr_mult=params.get("stop_atr"),
            use_struct_stop=False,
            tp_atr_mult=params.get("tp_atr"),
            tp_fraction=0.5 if params.get("tp_atr") is not None else 0.0,
            trail_breakeven_after_tp=False,
            cooldown_bars=5,
            limit_pct=lim,
        )

    return _walk_forward_long_generic(
        strategy_name=f"bottom_{variant}",
        feature_map=feature_map,
        signal_fn=sig_fn,
        param_grid=grid,
        cfg_builder=cfg_builder,
        limit_pct_map=limit_pct_map,
        mode=mode,
        min_train_years=min_train_years,
        rolling_years=rolling_years,
        oos_start_year=oos_start_year,
        oos_end_year=oos_end_year,
        min_train_trades=6,
        fixed_horizons=(20, 60, 120),
    )


def walk_forward_swing_strategy(
    feature_map: dict[str, pd.DataFrame],
    *,
    variant: str = "resonance_breakout",
    limit_pct_map: dict[str, float | None] | None = None,
    mode: str = "expanding",
    min_train_years: int = 5,
    rolling_years: int = 6,
    oos_start_year: int | None = None,
    oos_end_year: int | None = None,
    round_trip_cost: float = DEFAULT_ROUND_TRIP_COST,
) -> WalkForwardResult:
    """Walk-Forward validator for Strategy 3: Short-Term Swing Resonance (短线波段 5-20d)."""
    variant_map: dict[str, tuple[Callable[[pd.DataFrame, dict[str, Any]], np.ndarray], list[dict[str, Any]]]] = {
        "baseline_pullback": (
            signal_swing_baseline_pullback,
            [{"max_hold": 15, "stop_atr": None, "tp_atr": None}],
        ),
        "baseline_breakout": (
            signal_swing_baseline_breakout,
            [{"max_hold": 15, "stop_atr": None, "tp_atr": None}],
        ),
        "resonance_pullback": (signal_swing_resonance_pullback, SWING_PULLBACK_GRID),
        "resonance_breakout": (signal_swing_resonance_breakout, SWING_BREAKOUT_GRID),
        "resonance_breakout_nostop": (
            signal_swing_resonance_breakout,
            [
                {"dist_max": d, "vol_min": v, "stop_atr": None, "tp_atr": None, "max_hold": h}
                for d in (0.06, 0.09)
                for v in (1.00, 1.15)
                for h in (10, 15, 20)
            ],
        ),
        "resonance_chan": (signal_swing_resonance_chan, SWING_CHAN_GRID),
    }
    if variant not in variant_map:
        raise ValueError(f"Unknown swing strategy variant: {variant}")
    sig_fn, grid = variant_map[variant]

    def cfg_builder(params: dict[str, Any], lim: float | None) -> TradeConfig:
        return TradeConfig(
            max_hold=int(params.get("max_hold", 15)),
            round_trip_cost=round_trip_cost,
            stop_atr_mult=params.get("stop_atr"),
            use_struct_stop=False,
            tp_atr_mult=params.get("tp_atr"),
            tp_fraction=0.5 if params.get("tp_atr") is not None else 0.0,
            trail_breakeven_after_tp=False,
            cooldown_bars=2,
            limit_pct=lim,
        )

    return _walk_forward_long_generic(
        strategy_name=f"swing_{variant}",
        feature_map=feature_map,
        signal_fn=sig_fn,
        param_grid=grid,
        cfg_builder=cfg_builder,
        limit_pct_map=limit_pct_map,
        mode=mode,
        min_train_years=min_train_years,
        rolling_years=rolling_years,
        oos_start_year=oos_start_year,
        oos_end_year=oos_end_year,
        min_train_trades=12,
        fixed_horizons=None,
    )


# ---------------------------------------------------------------------------
# Strategy 2B: Large-N Cross-Sectional Individual-Stock Dip Panel Walk-Forward
# ---------------------------------------------------------------------------


def walk_forward_dip_panel(
    dip_events: pd.DataFrame,
    market_feats: pd.DataFrame,
    valuation_df: pd.DataFrame,
    *,
    variant: str = "resonance_full",
    oos_start_year: int = 2013,
    oos_end_year: int = 2025,
    round_trip_cost: float = DEFAULT_ROUND_TRIP_COST,
) -> dict[str, Any]:
    """Expanding Walk-Forward on the 4,038-stock A-share dip panel (data/dip/events.parquet).

    Strict PIT & Label Maturity Guard:
      - Every event is joined strictly PIT on ``sig_date`` to market_feats and valuation_df.
      - For OOS test year Y, training ONLY includes events with ``sig_date <= (Y-1)-12-31``
        AND ``known120 <= (Y-1)-12-31`` so zero immature labels leak across year boundaries!
      - Net returns deduct exact 0.3% round-trip cost.
    """
    df = dip_events.copy()
    # Keep individual A-share stocks only (exclude the 3 index series embedded in events.parquet)
    df = df[~df["sym"].astype(str).str.startswith(("sh000", "sz399"))].copy()
    df["sig_date"] = pd.to_datetime(df["sig_date"]).dt.strftime("%Y-%m-%d")
    df["known60"] = pd.to_datetime(df["known60"], errors="coerce").dt.strftime("%Y-%m-%d")
    df["known120"] = pd.to_datetime(df["known120"], errors="coerce").dt.strftime("%Y-%m-%d")
    df["entry_year"] = df["sig_date"].str[:4].astype(int)

    # Strictly PIT join on sig_date
    mkt_aligned = align_context_pit(
        df["sig_date"],
        market_feats,
        ["dd_250d", "ma60_slope20", "omori_cooled", "above_ma20", "vol_expansion"],
        lag_days=0,
    )
    df["mkt_dd_250d"] = mkt_aligned["dd_250d"]
    df["mkt_ma60_slope20"] = mkt_aligned["ma60_slope20"]
    df["mkt_omori_cooled"] = mkt_aligned["omori_cooled"] > 0.5
    df["mkt_above_ma20"] = mkt_aligned["above_ma20"] > 0.5

    val_aligned = align_context_pit(
        df["sig_date"],
        valuation_df,
        ["erp_pct", "pbn_pct"],
        lag_days=0,
        max_stale_rows=20,
    )
    df["erp_pct"] = val_aligned["erp_pct"]
    df["pbn_pct"] = val_aligned["pbn_pct"]
    e = val_aligned["erp_pct"]
    p = val_aligned["pbn_pct"]
    df["val_score"] = np.where(np.isfinite(e) & np.isfinite(p), 0.5 * (e + p), np.where(np.isfinite(e), e, p))

    c_factor = (1.0 - round_trip_cost * 0.5) ** 2
    df["net_r60"] = np.where(df["r60"].notna(), (1.0 + df["r60"].astype(float)) * c_factor - 1.0, np.nan)
    df["net_r120"] = np.where(df["r120"].notna(), (1.0 + df["r120"].astype(float)) * c_factor - 1.0, np.nan)

    def apply_filter(frame: pd.DataFrame, params: dict[str, Any]) -> np.ndarray:
        if variant == "unconditional":
            return np.ones(len(frame), dtype=bool)
        if variant == "baseline_slow_bleed":
            return frame["age"].to_numpy(dtype=float) >= 60.0
        if variant == "baseline_mkt_dd":
            mdd = frame["mkt_dd_250d"].to_numpy(dtype=float)
            return np.isfinite(mdd) & (mdd <= -0.18)
        if variant == "resonance_ohlcv":
            mdd = frame["mkt_dd_250d"].to_numpy(dtype=float)
            rv = frame["rv20"].to_numpy(dtype=float)
            cool = frame["mkt_omori_cooled"].to_numpy(dtype=bool)
            return (
                np.isfinite(mdd)
                & (mdd <= float(params["mkt_dd_max"]))
                & ((not params["require_mkt_cool"]) | cool)
                & np.isfinite(rv)
                & (rv <= float(params["max_rv20"]))
            )
        # resonance_full: PIT Valuation + Market Regime/Stop-Falling + Stock Vol filter
        vs = frame["val_score"].to_numpy(dtype=float)
        mdd = frame["mkt_dd_250d"].to_numpy(dtype=float)
        rv = frame["rv20"].to_numpy(dtype=float)
        cool = frame["mkt_omori_cooled"].to_numpy(dtype=bool)
        return (
            np.isfinite(vs)
            & (vs >= float(params["val_th"]))
            & np.isfinite(mdd)
            & (mdd <= float(params["mkt_dd_max"]))
            & ((not params["require_mkt_cool"]) | cool)
            & np.isfinite(rv)
            & (rv <= float(params["max_rv20"]))
        )

    if variant in {"unconditional", "baseline_slow_bleed", "baseline_mkt_dd"}:
        grid = [{}]
    elif variant == "resonance_ohlcv":
        grid = [
            {"mkt_dd_max": mdd, "require_mkt_cool": cool, "max_rv20": rv}
            for mdd in (-0.10, -0.18, -0.25)
            for cool in (False, True)
            for rv in (0.60, 0.85)
        ]
    else:
        grid = DIP_PANEL_RESONANCE_GRID

    def summarize_panel(sub: pd.DataFrame) -> dict[str, Any]:
        s60 = sub[sub["net_r60"].notna()]
        s120 = sub[sub["net_r120"].notna()]
        r60 = s60["net_r60"].to_numpy(dtype=float)
        r120 = s120["net_r120"].to_numpy(dtype=float)
        m120 = s120["mdd120"].dropna().to_numpy(dtype=float)
        w120 = r120[r120 > 0]
        l120 = r120[r120 <= 0]
        pr120 = float(w120.mean() / abs(l120.mean())) if len(w120) and len(l120) else None
        pf120 = float(w120.sum() / abs(l120.sum())) if len(w120) and len(l120) else None
        w60 = r60[r60 > 0]
        l60 = r60[r60 <= 0]
        pr60 = float(w60.mean() / abs(l60.mean())) if len(w60) and len(l60) else None
        return {
            "n_60d": int(len(r60)),
            "win_60d": round(float((r60 > 0).mean()), 4) if len(r60) else None,
            "avg_60d": round(float(r60.mean()), 5) if len(r60) else None,
            "payoff_60d": round(pr60, 3) if pr60 is not None else None,
            "n_120d": int(len(r120)),
            "win_120d": round(float((r120 > 0).mean()), 4) if len(r120) else None,
            "avg_120d": round(float(r120.mean()), 5) if len(r120) else None,
            "median_120d": round(float(np.median(r120)), 5) if len(r120) else None,
            "payoff_120d": round(pr120, 3) if pr120 is not None else None,
            "pf_120d": round(pf120, 3) if pf120 is not None else None,
            "med_mdd_120d": round(float(np.median(m120)), 4) if len(m120) else None,
            "delisted_share": round(float(sub["delisted"].fillna(False).mean()), 4) if len(sub) else None,
        }

    oos_parts: list[pd.DataFrame] = []
    selected_by_year: dict[str, dict[str, Any]] = {}
    year_by_year: dict[str, dict[str, Any]] = {}

    for yr in range(oos_start_year, oos_end_year + 1):
        train_end = f"{yr - 1}-12-31"
        # STRICT MATURITY GUARD: only events whose 120d outcome was fully known on or before train_end!
        train_df = df[
            (df["sig_date"] >= "2007-05-01")
            & (df["sig_date"] <= train_end)
            & df["known120"].notna()
            & (df["known120"] <= train_end)
            & df["net_r120"].notna()
        ]
        if len(grid) == 1:
            best_params = dict(grid[0])
        else:
            best_params = dict(grid[0])
            best_score = -1e9
            for params in grid:
                m = apply_filter(train_df, params)
                sub = train_df.loc[m]
                if len(sub) < 50:
                    continue
                r = sub["net_r120"].to_numpy(dtype=float)
                mdd = sub["mdd120"].dropna().to_numpy(dtype=float)
                win = float((r > 0).mean())
                avg = float(r.mean())
                med_dd = abs(float(np.median(mdd))) if len(mdd) else 0.25
                # Equal-year-weighted average to avoid 2015 dominating every decision
                yr_means = sub.groupby("entry_year")["net_r120"].mean()
                yr_avg = float(yr_means.mean()) if len(yr_means) else avg
                sc = 0.5 * avg + 0.5 * yr_avg + 0.25 * (win - 0.5) - 0.5 * med_dd
                if sc > best_score:
                    best_score = sc
                    best_params = dict(params)

        selected_by_year[str(yr)] = best_params
        test_df = df[df["entry_year"] == yr]
        test_sel = test_df.loc[apply_filter(test_df, best_params)]
        year_by_year[str(yr)] = summarize_panel(test_sel)
        if not test_sel.empty:
            oos_parts.append(test_sel)

    oos_all = pd.concat(oos_parts, ignore_index=True) if oos_parts else pd.DataFrame()
    if not oos_all.empty:
        oos_all = oos_all.sort_values(["sig_date", "sym"]).reset_index(drop=True)
    return {
        "variant": variant,
        "oos_window": [oos_start_year, oos_end_year],
        "oos_metrics": summarize_panel(oos_all),
        "year_by_year": year_by_year,
        "selected_params_by_year": selected_by_year,
        "oos_events": oos_all,
    }


# ---------------------------------------------------------------------------
# Red-Team Statistical Audit: Episode Clustering, Block Bootstrap & Benchmarks
# ---------------------------------------------------------------------------


def cluster_signal_episodes(
    df: pd.DataFrame,
    date_col: str = "signal_date",
    gap_days: int = 60,
) -> pd.DataFrame:
    """Group consecutive signals separated by calendar gap <= ``gap_days`` into macro episodes.

    Returns a copy sorted by ``date_col`` with 1-indexed integer ``episode_id``.
    """
    if df is None or df.empty:
        out = pd.DataFrame() if df is None else df.copy()
        out["episode_id"] = pd.Series(dtype="int64")
        return out
    out = df.sort_values(date_col, kind="mergesort").reset_index(drop=True).copy()
    ts = pd.to_datetime(out[date_col])
    gaps = ts.diff().dt.days.fillna(0)
    out["episode_id"] = (gaps > int(gap_days)).cumsum().astype(int) + 1
    return out


def compute_index_forward_returns(
    index_ohlcv: pd.DataFrame,
    horizons: tuple[int, ...] = (60, 120),
    round_trip_cost: float = DEFAULT_ROUND_TRIP_COST,
) -> pd.DataFrame:
    """Compute strict T+1 forward net returns and MDDs for a benchmark index (e.g., sh000001).

    For signal date ``date[i]``: enters at ``open[i + 1]``, exits at ``close[i + H]``,
    applying exact ``(1 - round_trip_cost / 2) ** 2`` transaction cost.
    """
    df = index_ohlcv.sort_values("date").reset_index(drop=True)
    n = len(df)
    dates = df["date"].astype(str).str[:10].to_numpy(dtype="U10")
    o = df["open"].to_numpy(dtype=np.float64)
    c = df["close"].to_numpy(dtype=np.float64)
    c_factor = (1.0 - round_trip_cost * 0.5) ** 2

    out: dict[str, Any] = {"date": dates}
    for h in horizons:
        ret = np.full(n, np.nan, dtype=np.float64)
        mdd = np.full(n, np.nan, dtype=np.float64)
        if n > h + 1:
            idx = np.arange(0, n - h - 1)
            entry_o = o[idx + 1]
            valid = np.isfinite(entry_o) & (entry_o > 0)
            v_idx = idx[valid]
            if len(v_idx):
                eo = o[v_idx + 1]
                ret[v_idx] = (c[v_idx + h] / eo) * c_factor - 1.0
                win_min = np.min(np.lib.stride_tricks.sliding_window_view(c[1:], h), axis=1)[v_idx]
                mdd[v_idx] = win_min / eo - 1.0
        out[f"idx_ret_{h}d"] = ret
        out[f"idx_mdd_{h}d"] = mdd
    return pd.DataFrame(out)


def align_index_benchmark_to_dates(
    signal_dates: pd.Series,
    index_fwd: pd.DataFrame,
    cols: list[str] | None = None,
    *,
    max_calendar_lag: int = 5,
) -> pd.DataFrame:
    """Align same-day benchmark forward returns strictly causally to ``signal_dates``."""
    cols = cols or [c for c in index_fwd.columns if c != "date"]
    idx_df = index_fwd.sort_values("date").reset_index(drop=True)
    idx_ts = pd.to_datetime(idx_df["date"]).to_numpy(dtype="datetime64[D]")
    sig_ts = pd.to_datetime(signal_dates).to_numpy(dtype="datetime64[D]")

    pos = np.searchsorted(idx_ts, sig_ts, side="right") - 1
    out_data: dict[str, np.ndarray] = {}
    valid_pos = pos >= 0
    lag_days = np.full(len(sig_ts), 10**9, dtype=np.int64)
    if valid_pos.any():
        lag_days[valid_pos] = (sig_ts[valid_pos] - idx_ts[pos[valid_pos]]).astype("timedelta64[D]").astype(np.int64)
    ok = valid_pos & (lag_days <= int(max_calendar_lag))

    for col in cols:
        vals = idx_df[col].to_numpy(dtype=np.float64)
        arr = np.full(len(sig_ts), np.nan, dtype=np.float64)
        arr[ok] = vals[pos[ok]]
        out_data[col] = arr
    return pd.DataFrame(out_data, index=signal_dates.index)


def attach_asset_forward_horizons(
    df: pd.DataFrame,
    feature_map: dict[str, pd.DataFrame],
    *,
    date_col: str = "signal_date",
    symbol_col: str = "symbol",
    horizons: tuple[int, ...] = (60, 120),
    round_trip_cost: float = DEFAULT_ROUND_TRIP_COST,
) -> pd.DataFrame:
    """Attach exact T+1 asset-level forward net returns & MDDs onto a trade/signal table."""
    if df is None or df.empty:
        out = pd.DataFrame() if df is None else df.copy()
        for h in horizons:
            out[f"fwd_ret_{h}d"] = pd.Series(dtype="float64")
            out[f"fwd_mdd_{h}d"] = pd.Series(dtype="float64")
        return out

    out = df.copy()
    fwd_by_sym: dict[str, pd.DataFrame] = {}
    for sym, feats in feature_map.items():
        fwd_by_sym[sym] = compute_index_forward_returns(
            feats[["date", "open", "close"]],
            horizons=horizons,
            round_trip_cost=round_trip_cost,
        ).set_index("date")

    for h in horizons:
        r_vals = np.full(len(out), np.nan, dtype=np.float64)
        m_vals = np.full(len(out), np.nan, dtype=np.float64)
        for i, (sym, dt) in enumerate(zip(out[symbol_col].astype(str), out[date_col].astype(str).str[:10], strict=True)):
            tbl = fwd_by_sym.get(sym)
            if tbl is not None and dt in tbl.index:
                r_vals[i] = float(tbl.loc[dt, f"idx_ret_{h}d"])
                m_vals[i] = float(tbl.loc[dt, f"idx_mdd_{h}d"])
        out[f"fwd_ret_{h}d"] = r_vals
        out[f"fwd_mdd_{h}d"] = m_vals
    return out


def block_bootstrap_ci(
    df: pd.DataFrame,
    *,
    block_col: str,
    ret_col: str,
    n_boot: int = 2000,
    ci_level: float = 0.90,
    seed: int = 42,
) -> dict[str, Any]:
    """Deterministic block bootstrap CI resampling whole blocks (months or episodes).

    Computes both:
      - ``pooled_*_ci``: resamples M blocks with replacement, pools all observations in drawn blocks.
      - ``vote_*_ci``: resamples M blocks with replacement, equally weights each block's win rate / mean.
    """
    valid = df[[block_col, ret_col]].dropna().copy()
    if valid.empty:
        return {
            "n_blocks": 0,
            "pooled_wr_ci": [None, None],
            "pooled_ret_ci": [None, None],
            "vote_wr_ci": [None, None],
            "vote_ret_ci": [None, None],
        }

    blocks_ret: list[np.ndarray] = []
    block_wr: list[float] = []
    block_mean: list[float] = []
    for _, grp in valid.groupby(block_col, sort=True):
        arr = grp[ret_col].to_numpy(dtype=np.float64)
        if len(arr):
            blocks_ret.append(arr)
            block_wr.append(float((arr > 0.0).mean()))
            block_mean.append(float(arr.mean()))

    m = len(blocks_ret)
    if m == 0:
        return {
            "n_blocks": 0,
            "pooled_wr_ci": [None, None],
            "pooled_ret_ci": [None, None],
            "vote_wr_ci": [None, None],
            "vote_ret_ci": [None, None],
        }

    block_n = np.array([len(a) for a in blocks_ret], dtype=np.float64)
    block_wins = np.array([float((a > 0.0).sum()) for a in blocks_ret], dtype=np.float64)
    block_sum = np.array([float(a.sum()) for a in blocks_ret], dtype=np.float64)
    block_wr_arr = np.array(block_wr, dtype=np.float64)
    block_mean_arr = np.array(block_mean, dtype=np.float64)

    rng = np.random.default_rng(seed)
    draws = rng.integers(0, m, size=(int(n_boot), m))

    # Vectorized pooled bootstrap across all draws
    tot_n = block_n[draws].sum(axis=1)
    pooled_wr = block_wins[draws].sum(axis=1) / tot_n
    pooled_ret = block_sum[draws].sum(axis=1) / tot_n

    # Vectorized equal-block-vote bootstrap across all draws
    vote_wr = block_wr_arr[draws].mean(axis=1)
    vote_ret = block_mean_arr[draws].mean(axis=1)

    alpha = 0.5 * (1.0 - float(ci_level))
    q_lo, q_hi = alpha, 1.0 - alpha

    def _ci(x: np.ndarray, nd: int) -> list[float]:
        return [round(float(np.quantile(x, q_lo)), nd), round(float(np.quantile(x, q_hi)), nd)]

    return {
        "n_blocks": int(m),
        "pooled_wr_ci": _ci(pooled_wr, 4),
        "pooled_ret_ci": _ci(pooled_ret, 5),
        "vote_wr_ci": _ci(vote_wr, 4),
        "vote_ret_ci": _ci(vote_ret, 5),
    }


def _vote_summary(df: pd.DataFrame, group_col: str, ret_col: str) -> dict[str, Any]:
    valid = df[[group_col, ret_col]].dropna()
    if valid.empty:
        return {"n_groups": 0, "vote_wr": None, "pos_group_share": None, "pos_groups": 0, "vote_mean_ret": None}
    g = valid.groupby(group_col, sort=True)[ret_col]
    wrs = g.apply(lambda s: float((s > 0.0).mean()))
    means = g.mean()
    pos_cnt = int((means > 0.0).sum())
    return {
        "n_groups": int(len(means)),
        "vote_wr": round(float(wrs.mean()), 4),
        "pos_group_share": round(float(pos_cnt / len(means)), 4),
        "pos_groups": pos_cnt,
        "vote_mean_ret": round(float(means.mean()), 5),
    }


def redteam_cluster_audit(
    df: pd.DataFrame,
    *,
    date_col: str = "signal_date",
    primary_ret_col: str = "net_ret",
    ret60_col: str | None = None,
    ret120_col: str | None = None,
    mdd_col: str | None = None,
    index_fwd: pd.DataFrame | None = None,
    unfiltered_df: pd.DataFrame | None = None,
    unfilt_date_col: str = "sig_date",
    unfilt_ret60_col: str = "net_r60",
    unfilt_ret120_col: str = "net_r120",
    unfilt_mdd_col: str = "mdd120",
    gap_days: int = 60,
    n_boot: int = 2000,
    ci_level: float = 0.90,
    seed: int = 42,
) -> dict[str, Any]:
    """Comprehensive red-team statistical audit addressing cross-sectional & temporal clustering.

    Reports:
      - Independent macro episodes (calendar gap > ``gap_days``) & per-episode breakdown
      - Daily-vote (1 vote per unique date), monthly-vote, and episode-vote win rates
      - Monthly block-bootstrap 90% CI and episode block-bootstrap 90% CI
      - Same-day benchmark index (e.g. ``sh000001``) 60d & 120d WR and mean return
      - Same-day unfiltered dip pool benchmark (when ``unfiltered_df`` provided)
      - Sensitivity: excluding ``2022-04`` & ``2024-02``, plus ``2018-06..2018-09`` early-entry drawdown
    """
    if df is None or df.empty:
        return {"n_signals": 0, "n_episodes": 0, "episodes": []}

    work = cluster_signal_episodes(df, date_col=date_col, gap_days=gap_days)
    work["_date"] = work[date_col].astype(str).str[:10]
    work["_month"] = work["_date"].str[:7]

    if index_fwd is not None and not index_fwd.empty:
        aligned_idx = align_index_benchmark_to_dates(
            work["_date"],
            index_fwd,
            cols=[c for c in ("idx_ret_60d", "idx_ret_120d", "idx_mdd_60d", "idx_mdd_120d") if c in index_fwd.columns],
        )
        for c in aligned_idx.columns:
            work[c] = aligned_idx[c].to_numpy()

    # Primary return statistics
    prim_valid = work[work[primary_ret_col].notna()]
    p_arr = prim_valid[primary_ret_col].to_numpy(dtype=np.float64)
    raw_summary = {
        "n_signals": int(len(p_arr)),
        "win_rate": round(float((p_arr > 0.0).mean()), 4) if len(p_arr) else None,
        "mean_ret": round(float(p_arr.mean()), 5) if len(p_arr) else None,
        "median_ret": round(float(np.median(p_arr)), 5) if len(p_arr) else None,
    }

    daily_vote = _vote_summary(work, "_date", primary_ret_col)
    monthly_vote = _vote_summary(work, "_month", primary_ret_col)
    episode_vote = _vote_summary(work, "episode_id", primary_ret_col)
    monthly_boot = block_bootstrap_ci(
        work, block_col="_month", ret_col=primary_ret_col, n_boot=n_boot, ci_level=ci_level, seed=seed
    )
    episode_boot = block_bootstrap_ci(
        work, block_col="episode_id", ret_col=primary_ret_col, n_boot=n_boot, ci_level=ci_level, seed=seed + 1
    )

    ret120_monthly_boot = (
        block_bootstrap_ci(work, block_col="_month", ret_col=ret120_col, n_boot=n_boot, ci_level=ci_level, seed=seed + 2)
        if ret120_col and ret120_col in work.columns
        else None
    )
    ret120_episode_boot = (
        block_bootstrap_ci(work, block_col="episode_id", ret_col=ret120_col, n_boot=n_boot, ci_level=ci_level, seed=seed + 3)
        if ret120_col and ret120_col in work.columns
        else None
    )
    ret120_daily_vote = _vote_summary(work, "_date", ret120_col) if ret120_col and ret120_col in work.columns else None
    ret120_monthly_vote = _vote_summary(work, "_month", ret120_col) if ret120_col and ret120_col in work.columns else None
    ret120_episode_vote = _vote_summary(work, "episode_id", ret120_col) if ret120_col and ret120_col in work.columns else None

    # Same-day index benchmark (both signal-weighted and unique-day weighted)
    idx_bench: dict[str, Any] = {}
    if "idx_ret_60d" in work.columns:
        v60 = work["idx_ret_60d"].dropna().to_numpy(dtype=np.float64)
        idx_bench["n_60d"] = int(len(v60))
        idx_bench["sig_60d_wr"] = round(float((v60 > 0.0).mean()), 4) if len(v60) else None
        idx_bench["sig_60d_mean"] = round(float(v60.mean()), 5) if len(v60) else None
        uniq_d = work.drop_duplicates("_date")
        u60 = uniq_d["idx_ret_60d"].dropna().to_numpy(dtype=np.float64)
        idx_bench["n_unique_days_60d"] = int(len(u60))
        idx_bench["daily_60d_wr"] = round(float((u60 > 0.0).mean()), 4) if len(u60) else None
        idx_bench["daily_60d_mean"] = round(float(u60.mean()), 5) if len(u60) else None
    if "idx_ret_120d" in work.columns:
        v120 = work["idx_ret_120d"].dropna().to_numpy(dtype=np.float64)
        idx_bench["n_120d"] = int(len(v120))
        idx_bench["sig_120d_wr"] = round(float((v120 > 0.0).mean()), 4) if len(v120) else None
        idx_bench["sig_120d_mean"] = round(float(v120.mean()), 5) if len(v120) else None
        uniq_d = work.drop_duplicates("_date")
        u120 = uniq_d["idx_ret_120d"].dropna().to_numpy(dtype=np.float64)
        idx_bench["daily_120d_wr"] = round(float((u120 > 0.0).mean()), 4) if len(u120) else None
        idx_bench["daily_120d_mean"] = round(float(u120.mean()), 5) if len(u120) else None

    # Same-day unfiltered pool benchmark (for 4,038-stock dip panel)
    unfilt_bench: dict[str, Any] | None = None
    unfilt_indexed: pd.DataFrame | None = None
    if unfiltered_df is not None and not unfiltered_df.empty:
        u = unfiltered_df.copy()
        u["_date"] = u[unfilt_date_col].astype(str).str[:10]
        sig_dates_set = set(work["_date"].unique())
        u_same = u[u["_date"].isin(sig_dates_set)].copy()
        unfilt_indexed = u_same
        u60 = u_same[unfilt_ret60_col].dropna().to_numpy(dtype=np.float64) if unfilt_ret60_col in u_same else np.array([])
        u120 = u_same[unfilt_ret120_col].dropna().to_numpy(dtype=np.float64) if unfilt_ret120_col in u_same else np.array([])
        umdd = u_same[unfilt_mdd_col].dropna().to_numpy(dtype=np.float64) if unfilt_mdd_col in u_same else np.array([])
        unfilt_bench = {
            "n_events": int(len(u_same)),
            "n_unique_days": int(u_same["_date"].nunique()),
            "win_60d": round(float((u60 > 0.0).mean()), 4) if len(u60) else None,
            "mean_60d": round(float(u60.mean()), 5) if len(u60) else None,
            "win_120d": round(float((u120 > 0.0).mean()), 4) if len(u120) else None,
            "mean_120d": round(float(u120.mean()), 5) if len(u120) else None,
            "med_mdd_120d": round(float(np.median(umdd)), 4) if len(umdd) else None,
            "daily_60d": _vote_summary(u_same, "_date", unfilt_ret60_col) if unfilt_ret60_col in u_same else None,
            "daily_120d": _vote_summary(u_same, "_date", unfilt_ret120_col) if unfilt_ret120_col in u_same else None,
        }

    # Per-episode breakdown
    episodes: list[dict[str, Any]] = []
    for eid, grp in work.groupby("episode_id", sort=True):
        gp = grp[primary_ret_col].dropna().to_numpy(dtype=np.float64)
        ep_row: dict[str, Any] = {
            "episode_id": int(eid),
            "start": str(grp["_date"].min()),
            "end": str(grp["_date"].max()),
            "n_signals": int(len(grp)),
            "n_days": int(grp["_date"].nunique()),
            "primary_wr": round(float((gp > 0.0).mean()), 4) if len(gp) else None,
            "primary_mean": round(float(gp.mean()), 5) if len(gp) else None,
            "profitable": bool(len(gp) > 0 and float(gp.mean()) > 0.0),
        }
        r60_c = ret60_col if (ret60_col and ret60_col in grp.columns) else None
        r120_c = ret120_col if (ret120_col and ret120_col in grp.columns) else None
        if r60_c is not None:
            g60 = grp[r60_c].dropna().to_numpy(dtype=np.float64)
            ep_row["win_60d"] = round(float((g60 > 0.0).mean()), 4) if len(g60) else None
            ep_row["mean_60d"] = round(float(g60.mean()), 5) if len(g60) else None
        else:
            ep_row["win_60d"] = None
            ep_row["mean_60d"] = None
        if r120_c is not None:
            g120 = grp[r120_c].dropna().to_numpy(dtype=np.float64)
            ep_row["win_120d"] = round(float((g120 > 0.0).mean()), 4) if len(g120) else None
            ep_row["mean_120d"] = round(float(g120.mean()), 5) if len(g120) else None
        else:
            ep_row["win_120d"] = None
            ep_row["mean_120d"] = None
        if mdd_col and mdd_col in grp.columns:
            gm = grp[mdd_col].dropna().to_numpy(dtype=np.float64)
            ep_row["med_mdd"] = round(float(np.median(gm)), 4) if len(gm) else None
        else:
            ep_row["med_mdd"] = None
        if "idx_ret_60d" in grp.columns:
            gi60 = grp["idx_ret_60d"].dropna().to_numpy(dtype=np.float64)
            ep_row["idx_60d_mean"] = round(float(gi60.mean()), 5) if len(gi60) else None
            ep_row["idx_60d_wr"] = round(float((gi60 > 0.0).mean()), 4) if len(gi60) else None
        else:
            ep_row["idx_60d_mean"] = None
            ep_row["idx_60d_wr"] = None
        if "idx_ret_120d" in grp.columns:
            gi120 = grp["idx_ret_120d"].dropna().to_numpy(dtype=np.float64)
            ep_row["idx_120d_mean"] = round(float(gi120.mean()), 5) if len(gi120) else None
        else:
            ep_row["idx_120d_mean"] = None
        if unfilt_indexed is not None:
            ep_dates = set(grp["_date"].unique())
            ug = unfilt_indexed[unfilt_indexed["_date"].isin(ep_dates)]
            ug60 = ug[unfilt_ret60_col].dropna().to_numpy(dtype=np.float64) if unfilt_ret60_col in ug else np.array([])
            ep_row["unfilt_n"] = int(len(ug))
            ep_row["unfilt_60d_wr"] = round(float((ug60 > 0.0).mean()), 4) if len(ug60) else None
            ep_row["unfilt_60d_mean"] = round(float(ug60.mean()), 5) if len(ug60) else None
        episodes.append(ep_row)

    # Sensitivity: ex-(2022-04 & 2024-02) and 2018-06..2018-09 early-entry drawdown
    def _subset_stats(sub: pd.DataFrame) -> dict[str, Any]:
        sp = sub[primary_ret_col].dropna().to_numpy(dtype=np.float64)
        res: dict[str, Any] = {
            "n": int(len(sub)),
            "n_days": int(sub["_date"].nunique()) if not sub.empty else 0,
            "primary_wr": round(float((sp > 0.0).mean()), 4) if len(sp) else None,
            "primary_mean": round(float(sp.mean()), 5) if len(sp) else None,
        }
        if ret60_col and ret60_col in sub.columns:
            s60 = sub[ret60_col].dropna().to_numpy(dtype=np.float64)
            res["win_60d"] = round(float((s60 > 0.0).mean()), 4) if len(s60) else None
            res["mean_60d"] = round(float(s60.mean()), 5) if len(s60) else None
        if ret120_col and ret120_col in sub.columns:
            s120 = sub[ret120_col].dropna().to_numpy(dtype=np.float64)
            res["win_120d"] = round(float((s120 > 0.0).mean()), 4) if len(s120) else None
            res["mean_120d"] = round(float(s120.mean()), 5) if len(s120) else None
        if mdd_col and mdd_col in sub.columns:
            sm = sub[mdd_col].dropna().to_numpy(dtype=np.float64)
            res["med_mdd"] = round(float(np.median(sm)), 4) if len(sm) else None
            res["p25_mdd"] = round(float(np.quantile(sm, 0.25)), 4) if len(sm) else None
            res["worst_mdd"] = round(float(np.min(sm)), 4) if len(sm) else None
        if "idx_ret_60d" in sub.columns:
            si60 = sub["idx_ret_60d"].dropna().to_numpy(dtype=np.float64)
            res["idx_60d_wr"] = round(float((si60 > 0.0).mean()), 4) if len(si60) else None
            res["idx_60d_mean"] = round(float(si60.mean()), 5) if len(si60) else None
        return res

    ex_2204_2402 = work[~work["_month"].isin({"2022-04", "2024-02"})]
    early_2018 = work[(work["_date"] >= "2018-06-01") & (work["_date"] <= "2018-09-30")]

    return {
        "n_signals": int(len(work)),
        "n_unique_days": int(work["_date"].nunique()),
        "n_months": int(work["_month"].nunique()),
        "n_episodes": int(len(episodes)),
        "profitable_episodes": int(sum(1 for e in episodes if e["profitable"])),
        "raw": raw_summary,
        "daily_vote": daily_vote,
        "monthly_vote": monthly_vote,
        "episode_vote": episode_vote,
        "monthly_bootstrap_ci90": monthly_boot,
        "episode_bootstrap_ci90": episode_boot,
        "ret120_daily_vote": ret120_daily_vote,
        "ret120_monthly_vote": ret120_monthly_vote,
        "ret120_episode_vote": ret120_episode_vote,
        "ret120_monthly_bootstrap_ci90": ret120_monthly_boot,
        "ret120_episode_bootstrap_ci90": ret120_episode_boot,
        "index_benchmark": idx_bench,
        "unfiltered_same_day_benchmark": unfilt_bench,
        "episodes": episodes,
        "sensitivity_ex_2022_04_and_2024_02": _subset_stats(ex_2204_2402),
        "sensitivity_2018_06_to_09": _subset_stats(early_2018),
    }


# ---------------------------------------------------------------------------
# Website Integration Helper (Two-Layer Linkage Separation)
# ---------------------------------------------------------------------------


def classify_two_layer_state(
    latest_row: pd.Series | dict[str, Any],
    *,
    top_params: dict[str, Any] | None = None,
    bottom_params: dict[str, Any] | None = None,
    swing_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Produce a website-ready Two-Layer Linkage snapshot separating diagnosis & signal.

    Intended to feed into Stage 4 frontend (`decision-state` / `lppl-data.js`) without
    conflating background diagnostics ("状态诊断") with high-conviction triggers ("共振信号").
    """
    row = dict(latest_row)
    tp = top_params or {"dist_th": 0.20, "runup_th": 0.45, "erp_max": 0.30}
    bp = bottom_params or {"dd_th": -0.20, "val_th": 0.70, "min_days_peak": 20, "stop_atr": 2.0, "tp_atr": 3.5}
    sp = swing_params or {"dist_max": 0.09, "vol_min": 1.15, "stop_atr": 2.0, "tp_atr": 2.5}

    close = float(row.get("close", np.nan))
    atr14 = float(row.get("atr14", np.nan))
    dd250 = float(row.get("dd_250d", np.nan))
    dist120 = float(row.get("dist_ma120", np.nan))
    runup250 = float(row.get("runup_250d", np.nan))
    val_score = float(row.get("val_score", np.nan))
    erp_pct = float(row.get("erp_pct", np.nan))
    omori_cooled = bool(row.get("omori_cooled", False))
    above_ma20 = bool(row.get("above_ma20", False))
    ma20_flat = bool(row.get("ma20_flattening", False))
    mkt_regime = str(row.get("mkt_regime", "range"))
    mkt_above_ma60 = bool(row.get("mkt_above_ma60", False))

    # Layer 1: Mid-term diagnosis (always shown transparently)
    top_armed = bool(
        np.isfinite(dist120)
        and dist120 >= float(tp.get("dist_th", 0.20))
        and np.isfinite(runup250)
        and runup250 >= float(tp.get("runup_th", 0.45))
        and ((not np.isfinite(erp_pct)) or erp_pct <= float(tp.get("erp_max", 0.30)))
    )
    bottom_zone = bool(
        np.isfinite(dd250)
        and dd250 <= float(bp.get("dd_th", -0.20))
        and ((not np.isfinite(val_score)) or val_score >= float(bp.get("val_th", 0.70)))
    )

    # Layer 2: High-conviction resonance triggers (strict, rare by design)
    top_signal = bool(top_armed and (not above_ma20))
    bottom_signal = bool(
        bottom_zone
        and omori_cooled
        and above_ma20
        and ma20_flat
        and float(row.get("days_since_peak_250d", 0.0)) >= float(bp.get("min_days_peak", 20))
    )
    swing_allowed = bool(mkt_above_ma60 and close > float(row.get("ma60", np.inf)) and (not top_armed))

    stop_ref = round(close - float(sp.get("stop_atr", 2.0)) * atr14, 3) if np.isfinite(close) and np.isfinite(atr14) else None
    tp_ref = round(close + float(sp.get("tp_atr", 2.5)) * atr14, 3) if np.isfinite(close) and np.isfinite(atr14) else None

    return {
        "asof": row.get("date"),
        "mid_term": {
            "market_regime": mkt_regime,
            "fall_type": row.get("fall_type", "none"),
            "top_exhaustion_score": row.get("top_exhaustion_score"),
            "top_zone_armed": top_armed,
            "bottom_odds_zone": bottom_zone,
            "swing_regime_allowed": swing_allowed,
        },
        "short_term": {
            "above_ma20": above_ma20,
            "omori_cooled": omori_cooled,
            "chan_pos": row.get("chan_pos", "none"),
            "chan_dir": int(row.get("chan_dir", 0)),
        },
        "resonance_signals": {
            "top_escape_signal": top_signal,
            "bottom_reentry_signal": bottom_signal,
            "swing_regime_gate_open": swing_allowed,
        },
        "risk_levels": {
            "atr14": round(atr14, 4) if np.isfinite(atr14) else None,
            "suggested_stop_ref": stop_ref,
            "suggested_tp1_ref": tp_ref,
        },
        "evidence": "walk_forward",
    }
