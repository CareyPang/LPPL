"""Stage 3B Walk-Forward Multi-Factor Strategy Engine.

Strictly Point-in-Time (PIT), zero-lookahead, T+1 execution with 0.3% round-trip
transaction cost, implementing the Two-Layer Linkage (Mid-term 1-12m Direction +
Short-term 5-20d Rhythm) and High-Conviction Resonance Separation paradigm.
"""

from __future__ import annotations

from .multifactor_wf import (
    BOTTOM_OHLCV_GRID,
    BOTTOM_RESONANCE_GRID,
    DEFAULT_ROUND_TRIP_COST,
    DIP_PANEL_RESONANCE_GRID,
    SWING_BREAKOUT_GRID,
    SWING_CHAN_GRID,
    SWING_PULLBACK_GRID,
    TOP_OHLCV_GRID,
    TOP_RESONANCE_GRID,
    AssetData,
    TradeConfig,
    WalkForwardResult,
    align_context_pit,
    compute_multifactor_features,
    evaluate_top_events,
    load_breadth_pit,
    load_ohlcv_parquet,
    load_valuation_pit,
    simulate_long_trades,
    simulate_top_defense,
    summarize_trade_metrics,
    walk_forward_bottom_strategy,
    walk_forward_dip_panel,
    walk_forward_swing_strategy,
    walk_forward_top_strategy,
)

__all__ = [
    "AssetData",
    "BOTTOM_OHLCV_GRID",
    "BOTTOM_RESONANCE_GRID",
    "DEFAULT_ROUND_TRIP_COST",
    "DIP_PANEL_RESONANCE_GRID",
    "SWING_BREAKOUT_GRID",
    "SWING_CHAN_GRID",
    "SWING_PULLBACK_GRID",
    "TOP_OHLCV_GRID",
    "TOP_RESONANCE_GRID",
    "TradeConfig",
    "WalkForwardResult",
    "align_context_pit",
    "compute_multifactor_features",
    "evaluate_top_events",
    "load_breadth_pit",
    "load_ohlcv_parquet",
    "load_valuation_pit",
    "simulate_long_trades",
    "simulate_top_defense",
    "summarize_trade_metrics",
    "walk_forward_bottom_strategy",
    "walk_forward_dip_panel",
    "walk_forward_swing_strategy",
    "walk_forward_top_strategy",
]
