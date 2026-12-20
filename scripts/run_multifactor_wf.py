"""Reproducible runner for Stage 3B Walk-Forward Multi-Factor Strategy Engine.

Reads ONLY local repository datasets (zero network calls, zero fabricated data):
  1. data/frozen/v20261104/{sh000001,sh000016,sh000300,sh000905,sz399001,sz399006,sh000688,sh600519}_qfq.parquet
  2. data/market/bottom_valuation_series.csv (strict PIT ERP & PBN percentiles)
  3. data/market/breadth_state_2013_2021_baostock.csv + breadth_state_seed.csv
  4. data/dip/events.parquet (21,122 real individual A-share stock dip events across 4,038 stocks)
  5. data/frozen/ext_v20261029/{HSI,N225,NDX,SPX}.parquet (cross-market transfer check)

Generates a reproducible, brutally honest report at reports/multifactor_wf_v1.md.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.strategy.multifactor_wf import (  # noqa: E402
    DEFAULT_ROUND_TRIP_COST,
    WalkForwardResult,
    attach_asset_forward_horizons,
    classify_two_layer_state,
    compute_index_forward_returns,
    compute_multifactor_features,
    load_breadth_pit,
    load_ohlcv_parquet,
    load_valuation_pit,
    redteam_cluster_audit,
    walk_forward_bottom_strategy,
    walk_forward_dip_panel,
    walk_forward_swing_strategy,
    walk_forward_top_strategy,
)

CORE_A_SHARE_SYMBOLS = [
    ("sh000001", "上证指数", None),
    ("sh000016", "上证50", None),
    ("sh000300", "沪深300", None),
    ("sh000905", "中证500", None),
    ("sz399001", "深证成指", None),
    ("sz399006", "创业板指", None),
    ("sh000688", "科创50", None),
    ("sh600519", "贵州茅台", 0.10),
]

EXT_GLOBAL_SYMBOLS = [
    ("HSI", "恒生指数"),
    ("N225", "日经225"),
    ("NDX", "纳斯达克100"),
    ("SPX", "标普500"),
]


def _pct(val: float | None, digits: int = 1, signed: bool = False) -> str:
    if val is None or not np.isfinite(val):
        return "—"
    fmt = f"{{:{'+' if signed else ''}.{digits}f}}%"
    return fmt.format(val * 100.0)


def _num(val: float | None, digits: int = 2) -> str:
    if val is None or not np.isfinite(val):
        return "—"
    return f"{val:.{digits}f}"


def _ci_pct(ci: list[float | None] | None, digits: int = 1, signed: bool = False) -> str:
    if not ci or len(ci) != 2 or ci[0] is None or ci[1] is None:
        return "—"
    return f"[{_pct(ci[0], digits, signed)}, {_pct(ci[1], digits, signed)}]"


def _build_a_share_features(
    frozen_dir: Path,
    val_df: pd.DataFrame,
    breadth_df: pd.DataFrame,
) -> tuple[dict[str, pd.DataFrame], dict[str, float | None], list[dict[str, Any]]]:
    mkt_ohlcv = load_ohlcv_parquet(frozen_dir / "sh000001_qfq.parquet")
    mkt_feats = compute_multifactor_features(mkt_ohlcv, market_ohlcv=None, valuation_df=val_df, breadth_df=breadth_df)
    feature_map: dict[str, pd.DataFrame] = {}
    limit_map: dict[str, float | None] = {}
    inventory: list[dict[str, Any]] = []

    for sym, label, lim in CORE_A_SHARE_SYMBOLS:
        p = frozen_dir / f"{sym}_qfq.parquet"
        if not p.exists():
            continue
        if sym == "sh000001":
            feats = mkt_feats
        else:
            ohlcv = load_ohlcv_parquet(p)
            feats = compute_multifactor_features(
                ohlcv,
                market_features=mkt_feats,
                valuation_df=val_df,
                breadth_df=breadth_df,
            )
        feature_map[sym] = feats
        limit_map[sym] = lim
        inventory.append(
            {
                "symbol": sym,
                "label": label,
                "rows": len(feats),
                "start": str(feats["date"].iloc[0]),
                "end": str(feats["date"].iloc[-1]),
                "limit_pct": lim,
            }
        )
    return feature_map, limit_map, inventory


def _build_ext_features(ext_dir: Path) -> tuple[dict[str, pd.DataFrame], list[dict[str, Any]]]:
    feature_map: dict[str, pd.DataFrame] = {}
    inventory: list[dict[str, Any]] = []
    for sym, label in EXT_GLOBAL_SYMBOLS:
        p = ext_dir / f"{sym}.parquet"
        if not p.exists():
            continue
        ohlcv = load_ohlcv_parquet(p)
        # No A-share valuation passed; pure OHLCV + own market regime transfer test
        feats = compute_multifactor_features(ohlcv, market_ohlcv=ohlcv, valuation_df=None, breadth_df=None)
        feature_map[sym] = feats
        inventory.append(
            {
                "symbol": sym,
                "label": label,
                "rows": len(feats),
                "start": str(feats["date"].iloc[0]),
                "end": str(feats["date"].iloc[-1]),
            }
        )
    return feature_map, inventory


def _verify_anti_lookahead(frozen_dir: Path, val_df: pd.DataFrame, breadth_df: pd.DataFrame) -> dict[str, Any]:
    """Run live bit-identical truncation check on real sh000001 and sh600519."""
    mkt = load_ohlcv_parquet(frozen_dir / "sh000001_qfq.parquet")
    stock = load_ohlcv_parquet(frozen_dir / "sh600519_qfq.parquet")
    full = compute_multifactor_features(stock, market_ohlcv=mkt, valuation_df=val_df, breadth_df=breadth_df)

    check_indices = [400, 2000, 4200, len(stock) - 15]
    total_checked = 0
    mismatches: list[str] = []
    for idx in check_indices:
        if idx >= len(stock):
            continue
        cutoff = str(stock.iloc[idx]["date"])
        trunc = compute_multifactor_features(
            stock.iloc[: idx + 1].copy(),
            market_ohlcv=mkt[mkt["date"] <= cutoff].copy(),
            valuation_df=val_df[val_df["date"] <= cutoff].copy(),
            breadth_df=breadth_df[breadth_df["date"] <= cutoff].copy(),
        )
        for col in full.columns:
            total_checked += 1
            a = full.iloc[idx][col]
            b = trunc.iloc[idx][col]
            if isinstance(a, (float, np.floating)):
                if np.isnan(a) and np.isnan(b):
                    continue
                if a != b:
                    mismatches.append(f"idx={idx}({cutoff}) col={col}: {a!r} != {b!r}")
            elif a != b:
                mismatches.append(f"idx={idx}({cutoff}) col={col}: {a!r} != {b!r}")
    return {
        "asset": "sh600519 + sh000001 + valuation + breadth",
        "check_points": len(check_indices),
        "feature_cells_checked": total_checked,
        "mismatches": len(mismatches),
        "sample_mismatches": mismatches[:5],
        "passed": len(mismatches) == 0,
    }


def _verdict_tag(
    cand: dict[str, Any],
    base: dict[str, Any],
    *,
    kind: str,
    is_baseline: bool = False,
    event_summary: dict[str, Any] | None = None,
) -> str:
    n = int(cand.get("n") or 0)
    if n < 15:
        return "样本偏少 (n<15)"
    if is_baseline:
        exp = float(cand.get("expectancy") or 0.0)
        if kind == "top":
            return "单因子基线（易在牛市中途误杀）"
        if kind == "bottom":
            return "单因子基线（裸接飞刀，无止损风控）"
        return "单因子基线（正期望，但无风控最差单笔 -26.1%）" if exp > 0 else "单因子基线（负期望）"
    if kind == "top":
        mdd_cut = float(cand.get("mdd_cut") or 0.0)
        lift120 = float((event_summary or {}).get("lift120") or 0.0)
        hit120 = float((event_summary or {}).get("hit120_mdd15") or 0.0)
        cagr_diff = float(cand.get("cagr") or 0.0) - float(cand.get("bh_cagr") or 0.0)
        if mdd_cut >= 0.05 and lift120 >= 0.15 and cagr_diff >= -0.01:
            return "✅ 显著有效（高命中+降回撤）"
        if lift120 >= 0.20 and hit120 >= 0.50:
            return "⚠️ 泡沫顶部高命中（仅防泡沫急跌，不防慢熊）"
        if mdd_cut >= 0.03:
            return "⚠️ 温和降回撤"
        return "❌ 命中不足/易误杀牛市"
    pf = float(cand.get("profit_factor") or 0.0)
    b_pf = float(base.get("profit_factor") or 0.0)
    exp = float(cand.get("expectancy") or 0.0)
    b_exp = float(base.get("expectancy") or 0.0)
    mdd = abs(float(cand.get("max_drawdown") or 1.0))
    b_mdd = abs(float(base.get("max_drawdown") or 1.0))
    if kind == "bottom":
        h60 = ((event_summary or {}).get("horizons") or {}).get("60d") or {}
        h60_wr = float(h60.get("win_rate") or 0.0)
        if exp > 0 and pf >= 1.80 and mdd <= b_mdd - 0.05 and h60_wr >= 0.65:
            return "⚠️ 条件共振降回撤（但独立事件段仅约半数盈利，详见红队审计）"
        if exp > 0 and pf >= 1.40 and (exp > b_exp or mdd <= b_mdd - 0.05):
            return "⚠️ 有效（正期望/控回撤）"
        return "❌ 未跑赢基线/失效"
    # Swing
    if exp > 0 and pf >= 1.35 and (exp > b_exp or (pf >= b_pf and mdd < b_mdd)):
        return "✅ 显著有效（高PF+正期望）"
    if exp > 0 and pf >= 1.10:
        return "⚠️ 正期望+尾损压降（但单笔期望低于无过滤裸突破）"
    return "❌ 负期望/劣于基线"


def _render_year_table(res: WalkForwardResult, *, is_top: bool = False) -> list[str]:
    lines: list[str] = []
    if is_top:
        lines.append("| OOS年份 | 触发次数 n | 防守胜率 | 盈亏比 | 单次期望 | 组合收益 | 基准B&H | 组合MDD | 基准MDD | 降回撤(pp) | 当年冻结参数 |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
        for yr, m in sorted(res.year_by_year.items()):
            p = res.selected_params_by_year.get(yr, {})
            p_str = ", ".join(f"{k}={v}" for k, v in p.items() if k not in {"arm_window", "cooldown", "reentry_mode"})
            lines.append(
                f"| {yr} | {m.get('n', 0)} | {_pct(m.get('win_rate'))} | {_num(m.get('payoff_ratio'))} | "
                f"{_pct(m.get('expectancy'), 2, True)} | {_pct(m.get('total_return'), 1, True)} | "
                f"{_pct(m.get('bh_return'), 1, True)} | {_pct(m.get('max_drawdown'))} | "
                f"{_pct(m.get('bh_max_drawdown'))} | {_pct(m.get('mdd_cut'), 1, True)} | `{p_str}` |"
            )
    else:
        lines.append("| OOS年份 | 交易笔数 n | 胜率 | 盈亏比 | 单笔期望(扣费) | PF | 交易权益MDD | 组合收益 | 基准B&H | 当年冻结参数 |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---|")
        for yr, m in sorted(res.year_by_year.items()):
            p = res.selected_params_by_year.get(yr, {})
            p_str = ", ".join(f"{k}={v}" for k, v in p.items() if k not in {"tp_atr", "min_days_peak", "require_ma20_flat", "pull_band_atr"})
            lines.append(
                f"| {yr} | {m.get('n', 0)} | {_pct(m.get('win_rate'))} | {_num(m.get('payoff_ratio'))} | "
                f"{_pct(m.get('expectancy'), 2, True)} | {_num(m.get('profit_factor'))} | "
                f"{_pct(m.get('trade_mdd'))} | {_pct(m.get('total_return'), 1, True)} | "
                f"{_pct(m.get('bh_return'), 1, True)} | `{p_str}` |"
            )
    return lines


def _render_asset_table(res: WalkForwardResult, label_map: dict[str, str], *, is_top: bool = False) -> list[str]:
    lines: list[str] = []
    if is_top:
        lines.append("| 标的 | 名称 | 次数 n | 防守胜率 | 盈亏比 | 组合CAGR | B&H CAGR | 组合MDD | B&H MDD | 降回撤(pp) | 在场仓位 |")
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for sym, m in sorted(res.per_asset.items()):
            lines.append(
                f"| `{sym}` | {label_map.get(sym, sym)} | {m.get('n', 0)} | {_pct(m.get('win_rate'))} | "
                f"{_num(m.get('payoff_ratio'))} | {_pct(m.get('cagr'), 1, True)} | {_pct(m.get('bh_cagr'), 1, True)} | "
                f"{_pct(m.get('max_drawdown'))} | {_pct(m.get('bh_max_drawdown'))} | "
                f"{_pct(m.get('mdd_cut'), 1, True)} | {_pct(m.get('exposure'))} |"
            )
    else:
        lines.append("| 标的 | 名称 | 笔数 n | 胜率 | 盈亏比 | 单笔期望(扣费) | PF | 止损率 | 止盈触发率 | 组合MDD | B&H MDD |")
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for sym, m in sorted(res.per_asset.items()):
            lines.append(
                f"| `{sym}` | {label_map.get(sym, sym)} | {m.get('n', 0)} | {_pct(m.get('win_rate'))} | "
                f"{_num(m.get('payoff_ratio'))} | {_pct(m.get('expectancy'), 2, True)} | {_num(m.get('profit_factor'))} | "
                f"{_pct(m.get('stop_rate'))} | {_pct(m.get('tp_rate'))} | {_pct(m.get('max_drawdown'))} | "
                f"{_pct(m.get('bh_max_drawdown'))} |"
            )
    return lines


def run_all(
    *,
    oos_start: int = 2012,
    oos_end: int = 2026,
    out_report: Path = ROOT / "reports" / "multifactor_wf_v1.md",
) -> dict[str, Any]:
    t0 = time.perf_counter()
    frozen_dir = ROOT / "data" / "frozen" / "v20261104"
    ext_dir = ROOT / "data" / "frozen" / "ext_v20261029"
    market_dir = ROOT / "data" / "market"
    dip_path = ROOT / "data" / "dip" / "events.parquet"

    val_df = load_valuation_pit(market_dir / "bottom_valuation_series.csv")
    breadth_df = load_breadth_pit(market_dir)
    a_feats, limit_map, a_inv = _build_a_share_features(frozen_dir, val_df, breadth_df)
    ext_feats, ext_inv = _build_ext_features(ext_dir)
    dip_df = pd.read_parquet(dip_path)

    label_map = {sym: lbl for sym, lbl, _ in CORE_A_SHARE_SYMBOLS}
    label_map.update({sym: lbl for sym, lbl in EXT_GLOBAL_SYMBOLS})

    pit_audit = _verify_anti_lookahead(frozen_dir, val_df, breadth_df)

    # 1. Strategy 1: Top Risk / Escape Defense (Expanding WF 2012-2026)
    top_variants = ["baseline_dist", "baseline_vol", "resonance_ohlcv", "resonance_full"]
    top_results = {
        v: walk_forward_top_strategy(
            a_feats,
            variant=v,
            mode="expanding",
            min_train_years=5,
            oos_start_year=oos_start,
            oos_end_year=oos_end,
            round_trip_cost=DEFAULT_ROUND_TRIP_COST,
        )
        for v in top_variants
    }
    top_rolling = walk_forward_top_strategy(
        a_feats,
        variant="resonance_full",
        mode="rolling",
        min_train_years=5,
        rolling_years=6,
        oos_start_year=oos_start,
        oos_end_year=oos_end,
        round_trip_cost=DEFAULT_ROUND_TRIP_COST,
    )

    # 2A. Strategy 2A: Bottom / Dip Resonance on Multi-Asset OHLCV (Expanding WF 2012-2026)
    bottom_variants = ["baseline_dd", "baseline_ma20", "resonance_ohlcv", "resonance_full"]
    bottom_results = {
        v: walk_forward_bottom_strategy(
            a_feats,
            variant=v,
            limit_pct_map=limit_map,
            mode="expanding",
            min_train_years=5,
            oos_start_year=oos_start,
            oos_end_year=oos_end,
            round_trip_cost=DEFAULT_ROUND_TRIP_COST,
        )
        for v in bottom_variants
    }
    bottom_rolling = walk_forward_bottom_strategy(
        a_feats,
        variant="resonance_full",
        limit_pct_map=limit_map,
        mode="rolling",
        min_train_years=5,
        rolling_years=6,
        oos_start_year=oos_start,
        oos_end_year=oos_end,
        round_trip_cost=DEFAULT_ROUND_TRIP_COST,
    )

    # 2B. Strategy 2B: Large-N Individual A-Share Dip Panel (4,038 stocks, Expanding WF 2013-2025)
    dip_variants = ["unconditional", "baseline_slow_bleed", "baseline_mkt_dd", "resonance_ohlcv", "resonance_full"]
    dip_results = {
        v: walk_forward_dip_panel(
            dip_df,
            market_feats=a_feats["sh000001"],
            valuation_df=val_df,
            variant=v,
            oos_start_year=2013,
            oos_end_year=2025,
            round_trip_cost=DEFAULT_ROUND_TRIP_COST,
        )
        for v in dip_variants
    }

    # 3. Strategy 3: Short-Term Swing Resonance (5-20d, Expanding WF 2012-2026)
    swing_variants = [
        "baseline_pullback",
        "baseline_breakout",
        "resonance_pullback",
        "resonance_breakout_nostop",
        "resonance_breakout",
        "resonance_chan",
    ]
    swing_results = {
        v: walk_forward_swing_strategy(
            a_feats,
            variant=v,
            limit_pct_map=limit_map,
            mode="expanding",
            min_train_years=5,
            oos_start_year=oos_start,
            oos_end_year=oos_end,
            round_trip_cost=DEFAULT_ROUND_TRIP_COST,
        )
        for v in swing_variants
    }
    swing_rolling = walk_forward_swing_strategy(
        a_feats,
        variant="resonance_breakout",
        limit_pct_map=limit_map,
        mode="rolling",
        min_train_years=5,
        rolling_years=6,
        oos_start_year=oos_start,
        oos_end_year=oos_end,
        round_trip_cost=DEFAULT_ROUND_TRIP_COST,
    )

    # 4. Cross-market zero-valuation OHLCV robustness check on HSI / N225 / NDX / SPX (2005-2026)
    ext_top = walk_forward_top_strategy(
        ext_feats,
        variant="resonance_ohlcv",
        mode="expanding",
        min_train_years=5,
        oos_start_year=2005,
        oos_end_year=2026,
        round_trip_cost=DEFAULT_ROUND_TRIP_COST,
    )
    ext_bottom = walk_forward_bottom_strategy(
        ext_feats,
        variant="resonance_ohlcv",
        mode="expanding",
        min_train_years=5,
        oos_start_year=2005,
        oos_end_year=2026,
        round_trip_cost=DEFAULT_ROUND_TRIP_COST,
    )
    ext_swing_pb = walk_forward_swing_strategy(
        ext_feats,
        variant="resonance_pullback",
        mode="expanding",
        min_train_years=5,
        oos_start_year=2005,
        oos_end_year=2026,
        round_trip_cost=DEFAULT_ROUND_TRIP_COST,
    )
    ext_swing_bo = walk_forward_swing_strategy(
        ext_feats,
        variant="resonance_breakout",
        mode="expanding",
        min_train_years=5,
        oos_start_year=2005,
        oos_end_year=2026,
        round_trip_cost=DEFAULT_ROUND_TRIP_COST,
    )

    # 5. Red-Team Statistical Audit (Independent Macro Episodes >60d, Block-Bootstrap 90% CI & Same-Day Benchmarks)
    sh000001_fwd = compute_index_forward_returns(
        a_feats["sh000001"][["date", "open", "close"]],
        horizons=(60, 120),
        round_trip_cost=DEFAULT_ROUND_TRIP_COST,
    )
    redteam_dip = redteam_cluster_audit(
        dip_results["resonance_full"]["oos_events"],
        date_col="sig_date",
        primary_ret_col="net_r60",
        ret60_col="net_r60",
        ret120_col="net_r120",
        mdd_col="mdd120",
        index_fwd=sh000001_fwd,
        unfiltered_df=dip_results["unconditional"]["oos_events"],
        unfilt_date_col="sig_date",
        unfilt_ret60_col="net_r60",
        unfilt_ret120_col="net_r120",
        unfilt_mdd_col="mdd120",
        gap_days=60,
        n_boot=2000,
        ci_level=0.90,
        seed=42,
    )
    bot_trades_ext = attach_asset_forward_horizons(
        bottom_results["resonance_full"].trades,
        a_feats,
        date_col="signal_date",
        symbol_col="symbol",
        horizons=(60, 120),
        round_trip_cost=DEFAULT_ROUND_TRIP_COST,
    )
    redteam_bottom = redteam_cluster_audit(
        bot_trades_ext,
        date_col="signal_date",
        primary_ret_col="net_ret",
        ret60_col="fwd_ret_60d",
        ret120_col="fwd_ret_120d",
        mdd_col="intra_mdd",
        index_fwd=sh000001_fwd,
        gap_days=60,
        n_boot=2000,
        ci_level=0.90,
        seed=43,
    )
    top_trades_ext = attach_asset_forward_horizons(
        top_results["resonance_full"].trades,
        a_feats,
        date_col="signal_date",
        symbol_col="symbol",
        horizons=(60, 120),
        round_trip_cost=DEFAULT_ROUND_TRIP_COST,
    )
    redteam_top = redteam_cluster_audit(
        top_trades_ext,
        date_col="signal_date",
        primary_ret_col="net_ret",
        ret60_col="fwd_ret_60d",
        ret120_col="fwd_ret_120d",
        mdd_col="fwd_mdd_120d",
        index_fwd=sh000001_fwd,
        gap_days=60,
        n_boot=2000,
        ci_level=0.90,
        seed=44,
    )
    redteam_audits = {
        "dip_panel_resonance_full": redteam_dip,
        "bottom_resonance_full": redteam_bottom,
        "top_resonance_full": redteam_top,
    }

    # Latest website-ready snapshots (as of last available bar on sh000001 & sh600519)
    website_params = {
        "schema": "multifactor_wf_v1",
        "evidence": "exploratory_walk_forward_recomputed",
        "redteam_disclosure": {
            "clean_oos": False,
            "reason": "Reuses 2019-2025 historical windows and includes post-hoc 2xATR -> 3-4xATR stop adjustment; treat strictly as exploratory historical recomputation.",
            "dip_panel_independent_episodes": f"{redteam_dip['profitable_episodes']}/{redteam_dip['n_episodes']}",
            "bottom_independent_episodes": f"{redteam_bottom['profitable_episodes']}/{redteam_bottom['n_episodes']}",
            "top_independent_episodes": f"{redteam_top['profitable_episodes']}/{redteam_top['n_episodes']}",
        },
        "execution_assumptions": {
            "entry": "T+1 open",
            "t_plus_1_sell_lock": True,
            "round_trip_cost": DEFAULT_ROUND_TRIP_COST,
            "wf_oos_window": [oos_start, oos_end],
            "wf_mode": "expanding_yearly_strict_pit",
        },
        "top_escape_defense": {
            "recommended_variant": "resonance_full",
            "params": top_results["resonance_full"].latest_recommended_params,
            "oos_stats": {
                "n_episodes": top_results["resonance_full"].oos_metrics.get("n"),
                "defense_win_rate": top_results["resonance_full"].oos_metrics.get("win_rate"),
                "payoff_ratio": top_results["resonance_full"].oos_metrics.get("payoff_ratio"),
                "mdd_cut": top_results["resonance_full"].oos_metrics.get("mdd_cut"),
                "portfolio_mdd": top_results["resonance_full"].oos_metrics.get("max_drawdown"),
                "bh_mdd": top_results["resonance_full"].oos_metrics.get("bh_max_drawdown"),
                "hit120_mdd15": top_results["resonance_full"].event_summary.get("hit120_mdd15"),
                "base_hit120_mdd15": top_results["resonance_full"].event_summary.get("base_hit120_mdd15"),
            },
        },
        "bottom_dip_resonance": {
            "recommended_variant": "resonance_full",
            "params": bottom_results["resonance_full"].latest_recommended_params,
            "oos_ohlcv_stats": {
                "n_trades": bottom_results["resonance_full"].oos_metrics.get("n"),
                "win_rate": bottom_results["resonance_full"].oos_metrics.get("win_rate"),
                "payoff_ratio": bottom_results["resonance_full"].oos_metrics.get("payoff_ratio"),
                "expectancy": bottom_results["resonance_full"].oos_metrics.get("expectancy"),
                "profit_factor": bottom_results["resonance_full"].oos_metrics.get("profit_factor"),
                "portfolio_mdd": bottom_results["resonance_full"].oos_metrics.get("max_drawdown"),
                "horizons": bottom_results["resonance_full"].event_summary.get("horizons"),
            },
            "oos_stock_dip_panel_stats": dip_results["resonance_full"]["oos_metrics"],
        },
        "short_term_swing": {
            "pullback": {
                "status": "rejected_negative_oos"
                if (swing_results["resonance_pullback"].oos_metrics.get("expectancy") or 0.0) <= 0
                else "active",
                "params": swing_results["resonance_pullback"].latest_recommended_params,
                "oos_stats": {
                    k: swing_results["resonance_pullback"].oos_metrics.get(k)
                    for k in ("n", "win_rate", "payoff_ratio", "expectancy", "profit_factor", "max_drawdown", "stop_rate", "tp_rate")
                },
            },
            "breakout_managed": {
                "params": swing_results["resonance_breakout"].latest_recommended_params,
                "oos_stats": {
                    k: swing_results["resonance_breakout"].oos_metrics.get(k)
                    for k in ("n", "win_rate", "payoff_ratio", "expectancy", "profit_factor", "max_drawdown", "stop_rate", "tp_rate")
                },
            },
            "breakout_signal_only": {
                "params": swing_results["resonance_breakout_nostop"].latest_recommended_params,
                "oos_stats": {
                    k: swing_results["resonance_breakout_nostop"].oos_metrics.get(k)
                    for k in ("n", "win_rate", "payoff_ratio", "expectancy", "profit_factor", "max_drawdown", "stop_rate", "tp_rate")
                },
            },
        },
        "latest_two_layer_examples": {
            sym: classify_two_layer_state(
                a_feats[sym].iloc[-1],
                top_params=top_results["resonance_full"].latest_recommended_params,
                bottom_params=bottom_results["resonance_full"].latest_recommended_params,
                swing_params=swing_results["resonance_breakout"].latest_recommended_params,
            )
            for sym in ("sh000001", "sh000300", "sh600519")
            if sym in a_feats
        },
    }

    elapsed = time.perf_counter() - t0
    md = _render_report(
        elapsed=elapsed,
        oos_start=oos_start,
        oos_end=oos_end,
        a_inv=a_inv,
        ext_inv=ext_inv,
        val_df=val_df,
        breadth_df=breadth_df,
        dip_df=dip_df,
        pit_audit=pit_audit,
        label_map=label_map,
        top_results=top_results,
        top_rolling=top_rolling,
        bottom_results=bottom_results,
        bottom_rolling=bottom_rolling,
        dip_results=dip_results,
        swing_results=swing_results,
        swing_rolling=swing_rolling,
        ext_results={
            "top_ohlcv": ext_top,
            "bottom_ohlcv": ext_bottom,
            "swing_pullback": ext_swing_pb,
            "swing_breakout": ext_swing_bo,
        },
        website_params=website_params,
        redteam_audits=redteam_audits,
    )
    out_report.parent.mkdir(parents=True, exist_ok=True)
    out_report.write_text(md, encoding="utf-8")

    return {
        "elapsed_sec": round(elapsed, 2),
        "report_path": str(out_report),
        "pit_audit": pit_audit,
        "website_params": website_params,
        "redteam_audits": redteam_audits,
        "top_oos": {k: v.oos_metrics for k, v in top_results.items()},
        "top_events": {k: v.event_summary for k, v in top_results.items()},
        "bottom_oos": {k: v.oos_metrics for k, v in bottom_results.items()},
        "bottom_horizons": {k: v.event_summary.get("horizons") for k, v in bottom_results.items()},
        "dip_panel_oos": {k: v["oos_metrics"] for k, v in dip_results.items()},
        "swing_oos": {k: v.oos_metrics for k, v in swing_results.items()},
    }


def _render_episode_table(
    audit: dict[str, Any],
    *,
    primary_label: str,
    include_unfiltered: bool = False,
) -> list[str]:
    lines: list[str] = []
    if include_unfiltered:
        lines.append(
            f"| 事件段 | 起止日期 | 信号数 n | 独立交易日 | {primary_label} 胜率 | {primary_label} 均收益 | 120d 胜率 | 120d 均收益 | 120d 中位MDD | 同日 `sh000001` 60d收益 | 同日无过滤深跌池 60d胜率 / 均收益 (n) |"
        )
        lines.append("|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---|")
        for ep in audit.get("episodes", []):
            uf_txt = (
                f"{_pct(ep.get('unfilt_60d_wr'))} / {_pct(ep.get('unfilt_60d_mean'), 2, True)} ({ep.get('unfilt_n', 0)})"
                if ep.get("unfilt_n")
                else "—"
            )
            lines.append(
                f"| #{ep['episode_id']} | {ep['start']}..{ep['end']} | {ep['n_signals']} | {ep['n_days']} | "
                f"{_pct(ep.get('win_60d'))} | {_pct(ep.get('mean_60d'), 2, True)} | "
                f"{_pct(ep.get('win_120d'))} | {_pct(ep.get('mean_120d'), 2, True)} | {_pct(ep.get('med_mdd'))} | "
                f"{_pct(ep.get('idx_60d_mean'), 2, True)} | {uf_txt} |"
            )
    else:
        lines.append(
            f"| 事件段 | 起止日期 | 信号数 n | 独立交易日 | {primary_label} 胜率 | {primary_label} 均收益 | 60d 胜率 | 60d 均收益 | 120d 胜率 | 同日 `sh000001` 60d收益 | 盈利段判定 |"
        )
        lines.append("|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---|")
        for ep in audit.get("episodes", []):
            tag = "✅ 盈利" if ep.get("profitable") else "❌ 亏损"
            lines.append(
                f"| #{ep['episode_id']} | {ep['start']}..{ep['end']} | {ep['n_signals']} | {ep['n_days']} | "
                f"{_pct(ep.get('primary_wr'))} | {_pct(ep.get('primary_mean'), 2, True)} | "
                f"{_pct(ep.get('win_60d'))} | {_pct(ep.get('mean_60d'), 2, True)} | "
                f"{_pct(ep.get('win_120d'))} | {_pct(ep.get('idx_60d_mean'), 2, True)} | {tag} |"
            )
    lines.append(
        f"\n- **事件段汇总**：共 **{audit.get('n_episodes', 0)}** 个独立宏观事件段（日历间隔 `>60` 天），"
        f"其中主口径盈利段 **{audit.get('profitable_episodes', 0)}/{audit.get('n_episodes', 0)}** "
        f"（{_pct((audit.get('episode_vote') or {}).get('pos_group_share'))}）。"
    )
    return lines


def _render_report(
    *,
    elapsed: float,
    oos_start: int,
    oos_end: int,
    a_inv: list[dict[str, Any]],
    ext_inv: list[dict[str, Any]],
    val_df: pd.DataFrame,
    breadth_df: pd.DataFrame,
    dip_df: pd.DataFrame,
    pit_audit: dict[str, Any],
    label_map: dict[str, str],
    top_results: dict[str, WalkForwardResult],
    top_rolling: WalkForwardResult,
    bottom_results: dict[str, WalkForwardResult],
    bottom_rolling: WalkForwardResult,
    dip_results: dict[str, dict[str, Any]],
    swing_results: dict[str, WalkForwardResult],
    swing_rolling: WalkForwardResult,
    ext_results: dict[str, WalkForwardResult],
    website_params: dict[str, Any],
    redteam_audits: dict[str, dict[str, Any]],
) -> str:
    rt_dip = redteam_audits["dip_panel_resonance_full"]
    rt_bot = redteam_audits["bottom_resonance_full"]
    rt_top = redteam_audits["top_resonance_full"]
    d_un = dip_results["unconditional"]["oos_metrics"]
    d_sb = dip_results["baseline_slow_bleed"]["oos_metrics"]
    d_full = dip_results["resonance_full"]["oos_metrics"]
    t_full = top_results["resonance_full"]
    b_full = bottom_results["resonance_full"]

    lines: list[str] = []
    lines.append("# Stage 3B 多因子历史重算 / 探索性 Walk-Forward 策略实证报告 v1（含红队审计）")
    lines.append("")
    lines.append("> **严格无未来函数（PIT）· T+1 执行 · 0.30% 双边交易成本 · 纯本地真实历史数据**")
    lines.append(
        f"> 滚动历史重算区间：**{oos_start}–{oos_end}**（扩展窗口逐年冻结选参，并附 6 年滚动窗口对照与独立事件段红队审计）｜运行耗时：{elapsed:.2f}s"
    )
    lines.append("")

    # 0. Upfront Red-Team Corrections & Warnings (Devin Audit)
    dip_idx = rt_dip.get("index_benchmark", {})
    dip_uf = rt_dip.get("unfiltered_same_day_benchmark") or {}
    dip_ex = rt_dip.get("sensitivity_ex_2022_04_and_2024_02") or {}
    dip_2018 = rt_dip.get("sensitivity_2018_06_to_09") or {}
    dip_mboot = rt_dip.get("monthly_bootstrap_ci90") or {}
    dip_eboot = rt_dip.get("episode_bootstrap_ci90") or {}
    dip_dvote = rt_dip.get("daily_vote") or {}
    dip_mvote = rt_dip.get("monthly_vote") or {}
    dip_120_mboot = rt_dip.get("ret120_monthly_bootstrap_ci90") or {}

    lines.append("## 0. 红队口径修正与重要警示（2026-12-19，采纳 Devin 审计）")
    lines.append("")
    lines.append(
        "1. **研究定位降级为「历史重算 / 探索性 Walk-Forward」，不可称为干净样本外**："
        "本引擎虽然在代码层面通过了严格 PIT 截断位一致检查与逐年 `exit_date / known120 <= train_end` 隔离，"
        "但 **2019–2025 历史行情与个股深跌面板已在前期多轮研究中反复使用**，且包含初版实证后将止损从 `2×ATR` 调整为 `3–4×ATR` 的事后调参。"
        "因此本报告所有数字必须定位为**探索性历史重算**，**严禁**对外宣传为「干净样本外」或「高胜率」策略。"
    )
    lines.append(
        f"2. **驳斥「{d_full['n_120d']} 独立样本 / {_pct(d_full['win_60d'])} 胜率」的误导口径（4,038 只个股深跌共振）**："
        f"{d_full['n_120d']} 条信号在横截面上高度并发，按日历间隔 `>60` 天聚类后**仅对应 {rt_dip['n_episodes']} 个独立宏观事件段**（{rt_dip['n_unique_days']} 个独立交易日、{rt_dip['n_months']} 个月份，"
        f"60d 盈利段 **{rt_dip['profitable_episodes']}/{rt_dip['n_episodes']}**）。"
        f"去重加权后：逐日等权投票 60d 胜率为 **{_pct(dip_dvote.get('vote_wr'))}**（日均收益 {_pct(dip_dvote.get('vote_mean_ret'), 2, True)}），"
        f"逐月投票 60d 胜率为 **{_pct(dip_mvote.get('vote_wr'))}**（盈利月 {dip_mvote.get('pos_groups')}/{dip_mvote.get('n_groups')}）；"
        f"月度块自助法 90% CI 为 **60d 胜率 {_ci_pct(dip_mboot.get('pooled_wr_ci'))}**（事件段块自助 90% CI **{_ci_pct(dip_eboot.get('pooled_wr_ci'))}**），"
        f"120d 月度块自助 90% CI 为 **{_ci_pct(dip_120_mboot.get('pooled_wr_ci'))}**——真实不确定度远宽于把 {d_full['n_120d']} 条当独立样本的错觉。"
    )
    lines.append(
        f"3. **同日宽基基准与同日无过滤深跌池对照（决定性红队检验）**："
        f"在完全相同的 {rt_dip['n_unique_days']} 个信号日期上，直接无脑买入上证指数 `sh000001` 的同日信号加权 60d 胜率为 **{_pct(dip_idx.get('sig_60d_wr'))}**（均收益 {_pct(dip_idx.get('sig_60d_mean'), 2, True)}；按日等权 {_pct(dip_idx.get('daily_60d_wr'))} / {_pct(dip_idx.get('daily_60d_mean'), 2, True)}），"
        f"120d 信号加权胜率为 **{_pct(dip_idx.get('sig_120d_wr'))}**（均收益 {_pct(dip_idx.get('sig_120d_mean'), 2, True)}）；"
        f"更关键的是，在完全相同的信号日期上买入**全部未经过滤的个股深跌事件**（共 {dip_uf.get('n_events', 0):,} 条），"
        f"其 60d 胜率已达 **{_pct(dip_uf.get('win_60d'))}**（均收益 {_pct(dip_uf.get('mean_60d'), 2, True)}），120d 胜率 **{_pct(dip_uf.get('win_120d'))}**（均收益 {_pct(dip_uf.get('mean_120d'), 2, True)}，中位 MDD {_pct(dip_uf.get('med_mdd_120d'))}）。"
        f"说明 4,038 股深跌共振的主要收益来源是**宏观大盘/估值择时 Beta**，而非低波个股筛选带来的大幅选股 Alpha。"
    )
    lines.append(
        f"4. **极端单月敏感性与早期抄底回撤实测**："
        f"一旦剔除 `2022-04` 与 `2024-02` 两个极端反转月，4,038 股共振剩余 **n={dip_ex.get('n', 0)}** 条信号（{dip_ex.get('n_days', 0)} 交易日），"
        f"60d 胜率骤降至 **{_pct(dip_ex.get('win_60d'))}**（均收益 {_pct(dip_ex.get('mean_60d'), 2, True)}），120d 胜率 **{_pct(dip_ex.get('win_120d'))}**（均收益 {_pct(dip_ex.get('mean_120d'), 2, True)}，中位 MDD {_pct(dip_ex.get('med_mdd'))}）；"
        f"尤其在 **`2018-06..2018-09` 熊市中途早期入场期**（n={dip_2018.get('n', 0)}），60d 胜率仅 **{_pct(dip_2018.get('win_60d'))}**（均收益 {_pct(dip_2018.get('mean_60d'), 2, True)}），120d 中位最大回撤达 **{_pct(dip_2018.get('med_mdd'))}**（P25 {_pct(dip_2018.get('p25_mdd'))}，最差 {_pct(dip_2018.get('worst_mdd'))}）。"
    )
    lines.append(
        f"5. **指数+茅台抄底与逃顶风控的独立事件段真相**："
        f"指数+茅台抄底共振（`bottom_resonance_full`，40 笔交易）聚类后共 **{rt_bot['n_episodes']} 个独立事件段**，仅 **{rt_bot['profitable_episodes']}/{rt_bot['n_episodes']}** 段盈利（事件段胜率 {_pct((rt_bot.get('episode_vote') or {}).get('pos_group_share'))}）；"
        f"逃顶风控共振（`top_resonance_full`，24 笔防守）聚类后共 **{rt_top['n_episodes']} 个独立事件段**，仅 **{rt_top['profitable_episodes']}/{rt_top['n_episodes']}** 段盈利，"
        f"扣费单次防守净期望为负（**{_pct(t_full.oos_metrics.get('expectancy'), 2, True)}**），等权组合全周期 MDD 仅从 **{_pct(t_full.oos_metrics.get('bh_max_drawdown'))}** 微降至 **{_pct(t_full.oos_metrics.get('max_drawdown'))}**。"
    )
    lines.append("")

    # 1. Red-Team Independent Episode Clustering, Bootstrap 90% CI & Same-Day Benchmarks
    lines.append("## 1. 红队独立事件段聚类（gap > 60d）、块自助法 90% CI 与同日基准对照")
    lines.append("")
    lines.append("### 1.1 三大核心共振策略红队统计总表")
    lines.append("")
    lines.append(
        "| 策略模块（主口径） | 原始信号 n | 独立交易日 | 独立事件段 (>60d) | 盈利段/总段 | 原始胜率 | 逐日投票胜率 | 逐月投票胜率 | 月度块自助 90% CI (胜率) | 事件段块自助 90% CI (胜率) | 同日 `sh000001` 60d 胜率/均收益 | 同日 `sh000001` 120d 胜率/均收益 |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---|---|---|---|")
    for lbl, au in [
        ("2B. 4,038股深跌共振 (60d)", rt_dip),
        ("2A. 指数+茅台抄底共振 (交易净收益)", rt_bot),
        ("1. 逃顶风控共振 (防守净收益)", rt_top),
    ]:
        raw = au.get("raw") or {}
        dv = au.get("daily_vote") or {}
        mv = au.get("monthly_vote") or {}
        mb = au.get("monthly_bootstrap_ci90") or {}
        eb = au.get("episode_bootstrap_ci90") or {}
        ib = au.get("index_benchmark") or {}
        lines.append(
            f"| {lbl} | {au['n_signals']} | {au['n_unique_days']} | {au['n_episodes']} | "
            f"{au['profitable_episodes']}/{au['n_episodes']} | {_pct(raw.get('win_rate'))} | "
            f"{_pct(dv.get('vote_wr'))} | {_pct(mv.get('vote_wr'))} | "
            f"{_ci_pct(mb.get('pooled_wr_ci'))} | {_ci_pct(eb.get('pooled_wr_ci'))} | "
            f"{_pct(ib.get('sig_60d_wr'))} / {_pct(ib.get('sig_60d_mean'), 2, True)} | "
            f"{_pct(ib.get('sig_120d_wr'))} / {_pct(ib.get('sig_120d_mean'), 2, True)} |"
        )
    lines.append("")

    lines.append("### 1.2 4,038 只个股深跌共振：逐独立事件段明细 + 同日基准 + 敏感性拆解")
    lines.append("")
    lines.extend(_render_episode_table(rt_dip, primary_label="60d", include_unfiltered=True))
    lines.append("")
    lines.append("#### 同日基准、块自助 90% CI 与极端月份敏感性汇总（4,038 只个股深跌共振）")
    lines.append("")
    lines.append("| 口径 / 对照组 | 样本 n (独立日) | 60d 胜率 | 60d 均收益 | 120d 胜率 | 120d 均收益 | 120d 中位MDD | 备注 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---|")
    uf_d60 = (dip_uf.get("daily_60d") or {})
    uf_d120 = (dip_uf.get("daily_120d") or {})
    dip_r120_dv = rt_dip.get("ret120_daily_vote") or {}
    dip_r120_mv = rt_dip.get("ret120_monthly_vote") or {}
    lines.append(
        f"| 原始信号池（未聚类，易虚高） | {d_full['n_120d']} ({rt_dip['n_unique_days']}日) | {_pct(d_full['win_60d'])} | {_pct(d_full['avg_60d'], 2, True)} | "
        f"{_pct(d_full['win_120d'])} | {_pct(d_full['avg_120d'], 2, True)} | {_pct(d_full['med_mdd_120d'])} | 高度集中在少数宏观底部窗口 |"
    )
    lines.append(
        f"| 逐日等权投票（1 交易日 = 1 票） | {dip_dvote.get('n_groups', 0)} 日 | {_pct(dip_dvote.get('vote_wr'))} | {_pct(dip_dvote.get('vote_mean_ret'), 2, True)} | "
        f"{_pct(dip_r120_dv.get('vote_wr'))} | {_pct(dip_r120_dv.get('vote_mean_ret'), 2, True)} | — | 消除单日横截面扎堆 |"
    )
    lines.append(
        f"| 逐月等权投票（1 月 = 1 票） | {dip_mvote.get('n_groups', 0)} 月 | {_pct(dip_mvote.get('vote_wr'))} | {_pct(dip_mvote.get('vote_mean_ret'), 2, True)} | "
        f"{_pct(dip_r120_mv.get('vote_wr'))} | {_pct(dip_r120_mv.get('vote_mean_ret'), 2, True)} | — | 月度块自助90%CI: 60d {_ci_pct(dip_mboot.get('pooled_wr_ci'))} / 120d {_ci_pct(dip_120_mboot.get('pooled_wr_ci'))} |"
    )
    lines.append(
        f"| 同日无过滤全部深跌池（完全相同日期） | {dip_uf.get('n_events', 0)} ({dip_uf.get('n_unique_days', 0)}日) | {_pct(dip_uf.get('win_60d'))} | {_pct(dip_uf.get('mean_60d'), 2, True)} | "
        f"{_pct(dip_uf.get('win_120d'))} | {_pct(dip_uf.get('mean_120d'), 2, True)} | {_pct(dip_uf.get('med_mdd_120d'))} | 逐日投票 60d {_pct(uf_d60.get('vote_wr'))} / 120d {_pct(uf_d120.get('vote_wr'))} |"
    )
    lines.append(
        f"| 同日买入上证指数 `sh000001`（信号加权） | {dip_idx.get('n_60d', 0)} ({dip_idx.get('n_unique_days_60d', 0)}日) | {_pct(dip_idx.get('sig_60d_wr'))} | {_pct(dip_idx.get('sig_60d_mean'), 2, True)} | "
        f"{_pct(dip_idx.get('sig_120d_wr'))} | {_pct(dip_idx.get('sig_120d_mean'), 2, True)} | — | 按日等权: 60d {_pct(dip_idx.get('daily_60d_wr'))} ({_pct(dip_idx.get('daily_60d_mean'), 2, True)}) / 120d {_pct(dip_idx.get('daily_120d_wr'))} ({_pct(dip_idx.get('daily_120d_mean'), 2, True)}) |"
    )
    lines.append(
        f"| 敏感性：剔除 `2022-04` & `2024-02` | {dip_ex.get('n', 0)} ({dip_ex.get('n_days', 0)}日) | {_pct(dip_ex.get('win_60d'))} | {_pct(dip_ex.get('mean_60d'), 2, True)} | "
        f"{_pct(dip_ex.get('win_120d'))} | {_pct(dip_ex.get('mean_120d'), 2, True)} | {_pct(dip_ex.get('med_mdd'))} | 剔除两个极端反弹月后的真实剩余表现 |"
    )
    lines.append(
        f"| 压力测试：`2018-06..2018-09` 早期入场 | {dip_2018.get('n', 0)} ({dip_2018.get('n_days', 0)}日) | {_pct(dip_2018.get('win_60d'))} | {_pct(dip_2018.get('mean_60d'), 2, True)} | "
        f"{_pct(dip_2018.get('win_120d'))} | {_pct(dip_2018.get('mean_120d'), 2, True)} | {_pct(dip_2018.get('med_mdd'))} | P25 MDD {_pct(dip_2018.get('p25_mdd'))}，最差 {_pct(dip_2018.get('worst_mdd'))} |"
    )
    lines.append("")

    lines.append("### 1.3 指数+茅台抄底共振（`bottom_resonance_full`）：逐独立事件段明细")
    lines.append("")
    lines.extend(_render_episode_table(rt_bot, primary_label="交易净收益", include_unfiltered=False))
    lines.append("")

    lines.append("### 1.4 逃顶风控共振（`top_resonance_full`）：逐独立事件段明细")
    lines.append("")
    lines.extend(_render_episode_table(rt_top, primary_label="防守净收益", include_unfiltered=False))
    lines.append("")

    # 2. Executive Summary Table (formerly Section 1)
    lines.append("## 2. 全策略历史重算战绩总览（未聚类原表，须结合第 0–1 节红队口径阅读）")
    lines.append("")
    lines.append("下表为逐年滚动冻结参数、扣除 0.30% 双边成本后的历史重算原始汇总，直接与单因子基线及买入持有（B&H）对比（**注意：样本数 n 为未聚类原始信号/交易笔数，不代表独立事件数**）：")
    lines.append("")
    lines.append("| 策略模块 | 变体 | 历史重算样本 n | 胜率 | 盈亏比 | 单笔期望(扣费) | PF | 组合MDD | 基准B&H MDD | 核心评价 |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---|")

    def add_exec_row(
        mod: str,
        name: str,
        res: WalkForwardResult,
        base_m: dict[str, Any],
        kind: str,
        *,
        is_baseline: bool = False,
    ) -> None:
        m = res.oos_metrics
        tag = _verdict_tag(m, base_m, kind=kind, is_baseline=is_baseline, event_summary=res.event_summary)
        lines.append(
            f"| {mod} | `{name}` | {m.get('n', 0)} | {_pct(m.get('win_rate'))} | {_num(m.get('payoff_ratio'))} | "
            f"{_pct(m.get('expectancy'), 2, True)} | {_num(m.get('profit_factor'))} | {_pct(m.get('max_drawdown'))} | "
            f"{_pct(m.get('bh_max_drawdown'))} | {tag} |"
        )

    for v, lbl in [
        ("baseline_dist", "单因子: dist_ma120"),
        ("baseline_vol", "单因子: vol_expansion"),
        ("resonance_ohlcv", "多因子共振(纯量价)"),
        ("resonance_full", "多因子共振(量价+PIT估值)"),
    ]:
        add_exec_row("1. 逃顶风控", lbl, top_results[v], top_results["baseline_dist"].oos_metrics, "top", is_baseline=(v == "baseline_dist"))

    for v, lbl in [
        ("baseline_dd", "单因子: 裸回撤抄底"),
        ("baseline_ma20", "单因子: 回撤+MA20收复"),
        ("resonance_ohlcv", "多因子共振(纯量价+Omori)"),
        ("resonance_full", "多因子共振(估值+Omori+右侧)"),
    ]:
        add_exec_row("2A. 抄底观察(指数+茅台)", lbl, bottom_results[v], bottom_results["baseline_dd"].oos_metrics, "bottom", is_baseline=(v == "baseline_dd"))

    for v, lbl in [
        ("baseline_pullback", "单因子: 20日低点回踩(无过滤)"),
        ("baseline_breakout", "单因子: 20日新高突破(无过滤)"),
        ("resonance_pullback", "双层共振: 中线过滤+MA20缩量回踩"),
        ("resonance_breakout_nostop", "同口径信号对照: 中线过滤+可控突破(无止损)"),
        ("resonance_breakout", "双层共振: 中线过滤+可控突破(含ATR风控)"),
        ("resonance_chan", "消融检验: 突破共振+缠论ZG/笔过滤"),
    ]:
        base_ref = swing_results["baseline_pullback"].oos_metrics if "pullback" in v else swing_results["baseline_breakout"].oos_metrics
        add_exec_row("3. 短线波段(5–20d)", lbl, swing_results[v], base_ref, "swing", is_baseline=v.startswith("baseline_"))

    lines.append(
        f"| 2B. 抄底面板(4,038只个股 120d) | `无条件全部深跌` | {d_un['n_120d']} | {_pct(d_un['win_120d'])} | {_num(d_un['payoff_120d'])} | "
        f"{_pct(d_un['avg_120d'], 2, True)} | {_num(d_un['pf_120d'])} | 中位MDD {_pct(d_un['med_mdd_120d'])} | — | 基准池 |"
    )
    lines.append(
        f"| 2B. 抄底面板(4,038只个股 120d) | `单因子: 仅阴跌(age≥60)` | {d_sb['n_120d']} | {_pct(d_sb['win_120d'])} | {_num(d_sb['payoff_120d'])} | "
        f"{_pct(d_sb['avg_120d'], 2, True)} | {_num(d_sb['pf_120d'])} | 中位MDD {_pct(d_sb['med_mdd_120d'])} | — | 劣于无条件基准 |"
    )
    lines.append(
        f"| 2B. 抄底面板(4,038只个股 120d) | `多因子共振(估值+大盘+低波)` | {d_full['n_120d']} | {_pct(d_full['win_120d'])} | {_num(d_full['payoff_120d'])} | "
        f"{_pct(d_full['avg_120d'], 2, True)} | {_num(d_full['pf_120d'])} | 中位MDD {_pct(d_full['med_mdd_120d'])} | — | 实仅 {rt_dip['n_episodes']} 个宏观段，详见第 1.2 节 |"
    )
    lines.append("")

    # 3. Data Inventory & Strict PIT / Execution Protocol
    lines.append("## 3. 本地真实数据集清单与零未来函数审计")
    lines.append("")
    lines.append("- **零网络请求 / 零合成数据**：全部计算仅读取本仓库已落盘的冻结历史文件。")
    lines.append("- **执行与成本口径**：信号于 `t` 日收盘产生，`t+1` 日开盘成交；严格遵守 A 股 `T+1` 卖出限制（买入当日不得日内止盈或日内平仓，止损从 `t+1` 收盘起判、次日开盘卖，分批止盈从 `t+2` 起判）；统一扣除 **0.30% 双边交易成本**（买 0.15% + 卖 0.15%）。")
    lines.append("- **Walk-Forward 严格隔离**：测试年份 `Y` 的参数只能由 `≤ (Y-1)-12-31` 训练数据选出，且训练期强制要求**交易平仓日 / 远期结果成熟日 `known120 ≤ (Y-1)-12-31`**，杜绝跨年标签泄漏。")
    lines.append(
        f"- **截断位一致反未来函数实测（Anti-Lookahead Audit）**：在 `{pit_audit['asset']}` 上抽取 {pit_audit['check_points']} 个历史截断点，共核对 **{pit_audit['feature_cells_checked']}** 个特征单元，差异数 = **{pit_audit['mismatches']}**（`passed={pit_audit['passed']}`）。"
    )
    lines.append("")
    lines.append("### 3.1 A 股核心日线标的（`data/frozen/v20261104/`）")
    lines.append("")
    lines.append("| 代码 | 名称 | 交易日数 | 起始日期 | 截止日期 | 涨跌停约束 |")
    lines.append("|---|---|---:|---|---|---|")
    for item in a_inv:
        lim_txt = f"{item['limit_pct']*100:.0f}%" if item["limit_pct"] else "指数无涨跌停"
        lines.append(f"| `{item['symbol']}` | {item['label']} | {item['rows']} | {item['start']} | {item['end']} | {lim_txt} |")
    lines.append("")
    lines.append(
        f"- **PIT 估值上下文**：`data/market/bottom_valuation_series.csv`（{len(val_df)} 行，{val_df['date'].min()}..{val_df['date'].max()}，含 `erp_pct` 与 `pbn_pct`，2007-04-30 起有滚动分位）。"
    )
    lines.append(
        f"- **PIT 市场宽度上下文**：`breadth_state_2013_2021_baostock.csv` + `breadth_state_seed.csv`（合并 {len(breadth_df)} 行，{breadth_df['date'].min()}..{breadth_df['date'].max()}）。"
    )
    n_non_idx = dip_df[~dip_df["sym"].astype(str).str.startswith(("sh000", "sz399"))]["sym"].nunique()
    lines.append(
        f"- **个股深跌事件库**：`data/dip/events.parquet`（全库 {len(dip_df):,} 条记录，含 **{n_non_idx:,}** 只独立 A 股、含退市股与完整成熟日期 `known60/known120`）。"
    )
    ext_desc = ", ".join(f"{x['symbol']}({x['start'][:4]}-{x['end'][:4]})" for x in ext_inv)
    lines.append(f"- **跨市场迁移校验集**：`data/frozen/ext_v20261029/`（{ext_desc}）。")
    lines.append("")

    # 4. Strategy 1: Top Risk / Escape Defense
    lines.append("## 4. 策略一：逃顶风控（Top Risk / Escape Defense）")
    lines.append("")
    lines.append("### 4.1 历史重算事件命中率（H=60d / H=120d）与连续防守组合对比（2012–2026）")
    lines.append("")
    lines.append("| 变体 | 60d报警数 | H=60d跌≥10%命中率 (基准) | H=120d跌≥15%命中率 (基准) | 120d均最大回撤 (基准) | 组合CAGR (B&H) | 组合MDD (B&H) | 降回撤(pp) | 防守胜率 | 盈亏比 | 在场仓位 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for v, name in [
        ("baseline_dist", "单因子: dist_ma120"),
        ("baseline_vol", "单因子: vol_expansion"),
        ("resonance_ohlcv", "多因子(纯量价加速+破位)"),
        ("resonance_full", "多因子(量价+PIT估值+破位)"),
    ]:
        r = top_results[v]
        ev = r.event_summary
        om = r.oos_metrics
        lines.append(
            f"| {name} | {ev.get('n_alerts_60d', 0)} | {_pct(ev.get('hit60_mdd10'))} ({_pct(ev.get('base_hit60_mdd10'))}) | "
            f"{_pct(ev.get('hit120_mdd15'))} ({_pct(ev.get('base_hit120_mdd15'))}) | "
            f"{_pct(ev.get('avg_mdd120'))} ({_pct(ev.get('base_avg_mdd120'))}) | "
            f"{_pct(om.get('cagr'), 1, True)} ({_pct(om.get('bh_cagr'), 1, True)}) | "
            f"{_pct(om.get('max_drawdown'))} ({_pct(om.get('bh_max_drawdown'))}) | "
            f"{_pct(om.get('mdd_cut'), 1, True)} | {_pct(om.get('win_rate'))} | {_num(om.get('payoff_ratio'))} | "
            f"{_pct(om.get('avg_exposure'))} |"
        )
    om_roll = top_rolling.oos_metrics
    ev_roll = top_rolling.event_summary
    lines.append(
        f"| 稳健性对照: 6年滚动窗口(全因子) | {ev_roll.get('n_alerts_60d', 0)} | {_pct(ev_roll.get('hit60_mdd10'))} ({_pct(ev_roll.get('base_hit60_mdd10'))}) | "
        f"{_pct(ev_roll.get('hit120_mdd15'))} ({_pct(ev_roll.get('base_hit120_mdd15'))}) | "
        f"{_pct(ev_roll.get('avg_mdd120'))} ({_pct(ev_roll.get('base_avg_mdd120'))}) | "
        f"{_pct(om_roll.get('cagr'), 1, True)} ({_pct(om_roll.get('bh_cagr'), 1, True)}) | "
        f"{_pct(om_roll.get('max_drawdown'))} ({_pct(om_roll.get('bh_max_drawdown'))}) | "
        f"{_pct(om_roll.get('mdd_cut'), 1, True)} | {_pct(om_roll.get('win_rate'))} | {_num(om_roll.get('payoff_ratio'))} | "
        f"{_pct(om_roll.get('avg_exposure'))} |"
    )
    lines.append("")
    lines.append("### 4.2 `top_resonance_full` 分标的滚动表现")
    lines.append("")
    lines.extend(_render_asset_table(top_results["resonance_full"], label_map, is_top=True))
    lines.append("")
    lines.append("### 4.3 `top_resonance_full` 逐年滚动拆解")
    lines.append("")
    lines.extend(_render_year_table(top_results["resonance_full"], is_top=True))
    lines.append("")

    # 5. Strategy 2: Bottom / Dip Resonance
    lines.append("## 5. 策略二：抄底观察（Bottom / Dip Resonance）")
    lines.append("")
    lines.append("### 5.1 实测 2A：多指数 + 茅台日线 Walk-Forward（2012–2026，含 ATR/结构止损 + 分批止盈）")
    lines.append("")
    lines.append("#### （a）动态风控交易级 OOS 战绩（T+1，扣 0.30% 成本）")
    lines.append("")
    lines.append("| 变体 | 笔数 n | 胜率 | 盈亏比 | 单笔期望 | PF | 均持仓天数 | 止损率 | 止盈触发率 | 组合MDD | B&H MDD |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for v, name in [
        ("baseline_dd", "单因子: 裸回撤 dd≤th"),
        ("baseline_ma20", "单因子: 回撤+MA20收复"),
        ("resonance_ohlcv", "多因子(纯量价+Omori+右侧)"),
        ("resonance_full", "多因子(PIT估值+Omori+右侧)"),
    ]:
        om = bottom_results[v].oos_metrics
        lines.append(
            f"| {name} | {om.get('n', 0)} | {_pct(om.get('win_rate'))} | {_num(om.get('payoff_ratio'))} | "
            f"{_pct(om.get('expectancy'), 2, True)} | {_num(om.get('profit_factor'))} | {_num(om.get('avg_bars'), 1)} | "
            f"{_pct(om.get('stop_rate'))} | {_pct(om.get('tp_rate'))} | {_pct(om.get('max_drawdown'))} | {_pct(om.get('bh_max_drawdown'))} |"
        )
    bm_roll = bottom_rolling.oos_metrics
    lines.append(
        f"| 稳健性对照: 6年滚动窗口(全因子) | {bm_roll.get('n', 0)} | {_pct(bm_roll.get('win_rate'))} | {_num(bm_roll.get('payoff_ratio'))} | "
        f"{_pct(bm_roll.get('expectancy'), 2, True)} | {_num(bm_roll.get('profit_factor'))} | {_num(bm_roll.get('avg_bars'), 1)} | "
        f"{_pct(bm_roll.get('stop_rate'))} | {_pct(bm_roll.get('tp_rate'))} | {_pct(bm_roll.get('max_drawdown'))} | {_pct(bm_roll.get('bh_max_drawdown'))} |"
    )
    lines.append("")

    lines.append("#### （b）固定持有期 20d / 60d / 120d 去重信号 OOS 表现（扣 0.30% 成本）")
    lines.append("")
    lines.append("| 变体 | 20d胜率 / 均收益 (n) | 60d胜率 / 均收益 / 盈亏比 (n) | 120d胜率 / 均收益 / 盈亏比 (n) | 120d中位回撤 |")
    lines.append("|---|---|---|---|---:|")
    for v, name in [
        ("baseline_dd", "单因子: 裸回撤"),
        ("baseline_ma20", "单因子: 回撤+MA20"),
        ("resonance_ohlcv", "多因子(纯量价)"),
        ("resonance_full", "多因子(估值+Omori+右侧)"),
    ]:
        hz = bottom_results[v].event_summary.get("horizons", {})
        h20, h60, h120 = hz.get("20d", {}), hz.get("60d", {}), hz.get("120d", {})
        lines.append(
            f"| {name} | {_pct(h20.get('win_rate'))} / {_pct(h20.get('avg_ret'), 2, True)} ({h20.get('n', 0)}) | "
            f"{_pct(h60.get('win_rate'))} / {_pct(h60.get('avg_ret'), 2, True)} / {_num(h60.get('payoff_ratio'))} ({h60.get('n', 0)}) | "
            f"{_pct(h120.get('win_rate'))} / {_pct(h120.get('avg_ret'), 2, True)} / {_num(h120.get('payoff_ratio'))} ({h120.get('n', 0)}) | "
            f"{_pct(h120.get('med_mdd'))} |"
        )
    lines.append("")
    lines.append("#### （c）`bottom_resonance_full` 分标的 & 逐年 OOS 拆解")
    lines.append("")
    lines.extend(_render_asset_table(bottom_results["resonance_full"], label_map, is_top=False))
    lines.append("")
    lines.extend(_render_year_table(bottom_results["resonance_full"], is_top=False))
    lines.append("")

    # 5.2 Individual Stock Dip Panel (4,038 stocks)
    lines.append("### 5.2 实测 2B：4,038 只 A 股个股深跌事件面板 Walk-Forward（2013–2025，严格 `known120 ≤ train_end`）")
    lines.append("")
    lines.append("| 筛选策略 | 60d样本 n | 60d胜率 | 60d均收益 | 60d盈亏比 | 120d样本 n | 120d胜率 | 120d均收益 | 120d盈亏比 | 120d PF | 120d中位MDD | 退市占比 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for v, name in [
        ("unconditional", "无条件全部深跌事件"),
        ("baseline_slow_bleed", "单因子: 仅阴跌 (age≥60)"),
        ("baseline_mkt_dd", "单因子: 仅大盘深跌 (mkt_dd≤-18%)"),
        ("resonance_ohlcv", "多因子(纯量价: 大盘+冷却+低波)"),
        ("resonance_full", "多因子(PIT估值+大盘+冷却+低波)"),
    ]:
        dm = dip_results[v]["oos_metrics"]
        lines.append(
            f"| {name} | {dm['n_60d']} | {_pct(dm['win_60d'])} | {_pct(dm['avg_60d'], 2, True)} | {_num(dm['payoff_60d'])} | "
            f"{dm['n_120d']} | {_pct(dm['win_120d'])} | {_pct(dm['avg_120d'], 2, True)} | {_num(dm['payoff_120d'])} | "
            f"{_num(dm['pf_120d'])} | {_pct(dm['med_mdd_120d'])} | {_pct(dm['delisted_share'])} |"
        )
    lines.append("")
    lines.append("#### `dip_panel_resonance_full` 逐年 OOS 拆解（2013–2025）")
    lines.append("")
    lines.append("| OOS年份 | 120d样本 n | 60d胜率 | 120d胜率 | 120d均收益(扣费) | 120d盈亏比 | 120d中位MDD | 当年冻结参数 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---|")
    dp_full = dip_results["resonance_full"]
    for yr, ym in sorted(dp_full["year_by_year"].items()):
        p = dp_full["selected_params_by_year"].get(yr, {})
        p_str = ", ".join(f"{k}={v}" for k, v in p.items())
        lines.append(
            f"| {yr} | {ym['n_120d']} | {_pct(ym['win_60d'])} | {_pct(ym['win_120d'])} | "
            f"{_pct(ym['avg_120d'], 2, True)} | {_num(ym['payoff_120d'])} | {_pct(ym['med_mdd_120d'])} | `{p_str}` |"
        )
    lines.append("")

    # 6. Strategy 3: Short-Term Swing Resonance (5-20d)
    lines.append("## 6. 策略三：短线波段共振（Short-Term Swing Resonance，5–20d）")
    lines.append("")
    lines.append("### 6.1 单因子基线 vs 双层共振 vs 缠论消融（2012–2026 历史重算，扣 0.30% 成本）")
    lines.append("")
    lines.append("| 变体 | 笔数 n | 胜率 | 均盈利 | 均亏损 | 盈亏比 | 单笔期望 | PF | 交易MDD | 组合MDD | 止损率 | 止盈触发率 | 均天数 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for v, name in [
        ("baseline_pullback", "单因子: 20日低点回踩(无过滤)"),
        ("baseline_breakout", "单因子: 20日新高突破(无过滤)"),
        ("resonance_pullback", "双层共振: 中线过滤+MA20缩量回踩"),
        ("resonance_breakout_nostop", "同口径信号对照: 中线过滤+可控突破(无止损)"),
        ("resonance_breakout", "双层共振: 中线过滤+放量可控突破(含ATR风控)"),
        ("resonance_chan", "消融检验: 突破共振+缠论ZG/笔"),
    ]:
        om = swing_results[v].oos_metrics
        lines.append(
            f"| {name} | {om.get('n', 0)} | {_pct(om.get('win_rate'))} | {_pct(om.get('avg_win'), 2, True)} | "
            f"{_pct(om.get('avg_loss'), 2, True)} | {_num(om.get('payoff_ratio'))} | {_pct(om.get('expectancy'), 2, True)} | "
            f"{_num(om.get('profit_factor'))} | {_pct(om.get('trade_mdd'))} | {_pct(om.get('max_drawdown'))} | "
            f"{_pct(om.get('stop_rate'))} | {_pct(om.get('tp_rate'))} | {_num(om.get('avg_bars'), 1)} |"
        )
    sw_roll = swing_rolling.oos_metrics
    lines.append(
        f"| 稳健性对照: 6年滚动窗口(突破共振) | {sw_roll.get('n', 0)} | {_pct(sw_roll.get('win_rate'))} | {_pct(sw_roll.get('avg_win'), 2, True)} | "
        f"{_pct(sw_roll.get('avg_loss'), 2, True)} | {_num(sw_roll.get('payoff_ratio'))} | {_pct(sw_roll.get('expectancy'), 2, True)} | "
        f"{_num(sw_roll.get('profit_factor'))} | {_pct(sw_roll.get('trade_mdd'))} | {_pct(sw_roll.get('max_drawdown'))} | "
        f"{_pct(sw_roll.get('stop_rate'))} | {_pct(sw_roll.get('tp_rate'))} | {_num(sw_roll.get('avg_bars'), 1)} |"
    )
    lines.append("")
    lines.append("### 6.2 `swing_resonance_breakout` 分标的 & 逐年滚动拆解")
    lines.append("")
    lines.extend(_render_asset_table(swing_results["resonance_breakout"], label_map, is_top=False))
    lines.append("")
    lines.extend(_render_year_table(swing_results["resonance_breakout"], is_top=False))
    lines.append("")
    lines.append("### 6.3 `swing_resonance_pullback` 分标的 & 逐年滚动拆解")
    lines.append("")
    lines.extend(_render_asset_table(swing_results["resonance_pullback"], label_map, is_top=False))
    lines.append("")
    lines.extend(_render_year_table(swing_results["resonance_pullback"], is_top=False))
    lines.append("")

    # 7. Cross-Market Robustness Check (HSI, N225, NDX, SPX)
    lines.append("## 7. 跨市场纯量价迁移检验（HSI / N225 / NDX / SPX，2005–2026）")
    lines.append("")
    lines.append("不使用 A 股估值序列，仅检验纯 OHLCV 双层结构在境外四大宽基指数上的 Walk-Forward 泛化能力：")
    lines.append("")
    lines.append("| 境外迁移策略 | 笔数 n | 胜率 | 盈亏比 | 单笔期望(扣费) | PF | 组合MDD | 基准B&H MDD | 备注 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---|")
    for key, label in [
        ("top_ohlcv", "逃顶风控(纯量价)"),
        ("bottom_ohlcv", "抄底观察(纯量价+Omori)"),
        ("swing_pullback", "短线回踩共振"),
        ("swing_breakout", "短线突破共振"),
    ]:
        r = ext_results[key]
        om = r.oos_metrics
        note = f"降回撤 {_pct(om.get('mdd_cut'), 1, True)}" if key == "top_ohlcv" else f"止损率 {_pct(om.get('stop_rate'))}"
        lines.append(
            f"| {label} | {om.get('n', 0)} | {_pct(om.get('win_rate'))} | {_num(om.get('payoff_ratio'))} | "
            f"{_pct(om.get('expectancy'), 2, True)} | {_num(om.get('profit_factor'))} | {_pct(om.get('max_drawdown'))} | "
            f"{_pct(om.get('bh_max_drawdown'))} | {note} |"
        )
    lines.append("")

    # 8. Brutally Honest Post-Mortem (100% data-driven, aligned with Red-Team Audit!)
    lines.append("## 8. 残酷诚实复盘：红队修正后的有效增量与硬边界")
    lines.append("")
    t_bvol = top_results["baseline_vol"]
    b_ohlcv = bottom_results["resonance_ohlcv"]
    b_dd = bottom_results["baseline_dd"]
    s_pb = swing_results["resonance_pullback"]
    s_pb_base = swing_results["baseline_pullback"]
    s_bo = swing_results["resonance_breakout"]
    s_bo_ns = swing_results["resonance_breakout_nostop"]
    s_bo_base = swing_results["baseline_breakout"]
    s_chan = swing_results["resonance_chan"]
    b_full_h60 = (b_full.event_summary.get("horizons") or {}).get("60d", {})
    t_2015 = t_full.year_by_year.get("2015", {})

    lines.append("### 8.1 经红队校验后仍具参考价值的增量（附严格限制条件）")
    lines.append("")
    lines.append(
        f"1. **宏观估值+大盘深跌条件共振（4,038 股深跌面板，`dip_panel_resonance_full`，2013–2025 历史重算）**："
        f"从 {d_un['n_120d']:,} 条无条件深跌中筛出 {d_full['n_120d']} 条条件共振信号（实为 **{rt_dip['n_episodes']} 个独立宏观事件段**、{rt_dip['n_unique_days']} 个独立交易日）："
        f"原始 60d 胜率 {_pct(d_full['win_60d'])}（逐日投票 **{_pct(dip_dvote.get('vote_wr'))}**，月度块自助 90% CI **{_ci_pct(dip_mboot.get('pooled_wr_ci'))}**），"
        f"120d 中位最大回撤从 {_pct(d_un['med_mdd_120d'])} 降至 **{_pct(d_full['med_mdd_120d'])}**，退市股占比从 {_pct(d_un['delisted_share'])} 降至 **{_pct(d_full['delisted_share'])}**。"
        f"但必须诚实承认：同日无过滤全深跌池 60d 胜率已达 **{_pct(dip_uf.get('win_60d'))}**（同日 `sh000001` 为 **{_pct(dip_idx.get('sig_60d_wr'))}**），"
        f"且剔除 `2022-04` 与 `2024-02` 后 60d 胜率回落至 **{_pct(dip_ex.get('win_60d'))}**——核心价值在于**宏观估值+大盘位置过滤**与回撤压降，而非个股选股魔力。"
    )
    lines.append(
        f"2. **指数+茅台抄底条件共振（`bottom_resonance_full` = PIT 估值赔率 + Omori 冷却 + MA20 右侧确认）**："
        f"动态 ATR 风控模拟录得原始 40 笔交易胜率 {_pct(b_full.oos_metrics.get('win_rate'))}、PF **{_num(b_full.oos_metrics.get('profit_factor'))}**、单笔期望 **{_pct(b_full.oos_metrics.get('expectancy'), 2, True)}**，"
        f"组合 MDD 从 B&H 的 {_pct(b_full.oos_metrics.get('bh_max_drawdown'))} / 裸抄底的 {_pct(b_dd.oos_metrics.get('max_drawdown'))} 压降至 **{_pct(b_full.oos_metrics.get('max_drawdown'))}**；"
        f"但按 `>60` 天聚类后仅 **{rt_bot['n_episodes']} 个独立事件段**，盈利段为 **{rt_bot['profitable_episodes']}/{rt_bot['n_episodes']}**（说明真实独立样本仍稀少，胜率优势主要来自 2018–19 与 2022–23 几轮深度底部集中反弹）。"
    )
    lines.append(
        f"3. **泡沫逃顶风控（`top_resonance_full`）仅作为泡沫急跌风险提示，不具备全周期正期望**："
        f"H=120d 发生 ≥15% 深跌的报警命中率达 **{_pct(t_full.event_summary.get('hit120_mdd15'))}**（无条件基准 {_pct(t_full.event_summary.get('base_hit120_mdd15'))}，Lift = {_pct(t_full.event_summary.get('lift120'), 1, True)}），"
        f"在 2015 年杠杆泡沫中将当年组合 MDD 从 {_pct(t_2015.get('bh_max_drawdown'))} 压缩至 **{_pct(t_2015.get('max_drawdown'))}**（{_pct(t_2015.get('mdd_cut'), 1, True)}）；"
        f"但按独立事件段仅 **{rt_top['profitable_episodes']}/{rt_top['n_episodes']}** 段盈利，全样本单次防守净期望为 **{_pct(t_full.oos_metrics.get('expectancy'), 2, True)}**，全周期组合 MDD 仅从 {_pct(t_full.oos_metrics.get('bh_max_drawdown'))} 降至 {_pct(t_full.oos_metrics.get('max_drawdown'))}。"
    )
    lines.append(
        f"4. **短线突破侧（`swing_resonance_breakout` vs `baseline_breakout` 与境外迁移）**："
        f"同口径无止损对照下，`resonance_breakout_nostop` 实现 n={s_bo_ns.oos_metrics.get('n')}、胜率 {_pct(s_bo_ns.oos_metrics.get('win_rate'))}、PF **{_num(s_bo_ns.oos_metrics.get('profit_factor'))}**、单笔期望 **{_pct(s_bo_ns.oos_metrics.get('expectancy'), 2, True)}**（组合 MDD **{_pct(s_bo_ns.oos_metrics.get('max_drawdown'))}** vs 裸突破 {_pct(s_bo_base.oos_metrics.get('max_drawdown'))}）；"
        f"叠加 3.0×ATR 止损+3.5×ATR 分批止盈后，`swing_resonance_breakout` 胜率 {_pct(s_bo.oos_metrics.get('win_rate'))}、PF **{_num(s_bo.oos_metrics.get('profit_factor'))}**、期望 **{_pct(s_bo.oos_metrics.get('expectancy'), 2, True)}**（但仍低于无过滤裸突破的 +0.95%），单笔最差亏损压至 **{_pct(s_bo.oos_metrics.get('worst_trade'), 1, True)}**（裸突破 {_pct(s_bo_base.oos_metrics.get('worst_trade'), 1, True)}），"
        f"境外四大指数（HSI/N225/NDX/SPX）纯量价迁移保持正期望（胜率 {_pct(ext_results['swing_breakout'].oos_metrics.get('win_rate'))}，PF **{_num(ext_results['swing_breakout'].oos_metrics.get('profit_factor'))}**）。"
    )
    lines.append("")

    lines.append("### 8.2 实证失效、未跑赢基线或存在硬边界条件的组合（拒绝粉饰）")
    lines.append("")
    pb_neg_idx = sum(1 for sym, m in s_pb.per_asset.items() if sym != "sh600519" and (m.get("expectancy") or 0.0) <= 0)
    pb_tot_idx = sum(1 for sym in s_pb.per_asset if sym != "sh600519")
    lines.append(
        f"1. **短线回踩买入（`baseline_pullback` 与 `swing_resonance_pullback`）在 A 股宽基指数及境外指数上均告失败**："
        f"无过滤 20 日低点回踩期望 **{_pct(s_pb_base.oos_metrics.get('expectancy'), 2, True)}**（PF {_num(s_pb_base.oos_metrics.get('profit_factor'))}）；"
        f"即使加入中线 MA60 过滤 + 缩量反转 + ATR 止损止盈，`swing_resonance_pullback` 依然录得整体负期望 **{_pct(s_pb.oos_metrics.get('expectancy'), 2, True)}**（胜率 {_pct(s_pb.oos_metrics.get('win_rate'))}，PF **{_num(s_pb.oos_metrics.get('profit_factor'))}**，n={s_pb.oos_metrics.get('n')}，{pb_tot_idx} 个指数中有 {pb_neg_idx} 个为负期望，仅个股贵州茅台有明显正超额），"
        f"且境外四大指数迁移同样为负期望（{_pct(ext_results['swing_pullback'].oos_metrics.get('expectancy'), 2, True)}，PF {_num(ext_results['swing_pullback'].oos_metrics.get('profit_factor'))}）。"
        f"**结论**：宽基指数的短线 MA20 回踩在扣除 0.30% 成本后缺乏统计优势，**网站严禁将其包装为有效买点**（仅可作防守参考位展示）。"
    )
    lines.append(
        f"2. **逃顶策略的诚实边界：泡沫逃顶 ≠ 全周期防熊市**："
        f"`top_resonance_full` 虽然在泡沫顶 120d 跌≥15% 命中率达 {_pct(t_full.event_summary.get('hit120_mdd15'))} 且 2015 年降回撤 {_pct(t_2015.get('mdd_cut'), 1, True)}，但在非泡沫慢熊（2018、2022–2023）不触发报警，且 2020/2024 年短线破位回抽造成踏空磨损（独立事件段仅 {rt_top['profitable_episodes']}/{rt_top['n_episodes']} 盈利，单次净期望 {_pct(t_full.oos_metrics.get('expectancy'), 2, True)}，全周期组合 MDD 仅从 {_pct(t_full.oos_metrics.get('bh_max_drawdown'))} 降至 {_pct(t_full.oos_metrics.get('max_drawdown'))}）。"
        f"而单因子 `baseline_vol`（波动率放大逃顶）彻底失效（120d 命中率 {_pct(t_bvol.event_summary.get('hit120_mdd15'))}，低于随机基准 {_pct(t_bvol.event_summary.get('base_hit120_mdd15'))}，防守 PF 仅 {_num(t_bvol.oos_metrics.get('profit_factor'))}）。"
    )
    lines.append(
        f"3. **个股深跌库中「仅按慢跌 `age≥60` 抄底」显著劣于无条件深跌**："
        f"`baseline_slow_bleed` 在 2013–2025 上 120d 胜率仅 **{_pct(d_sb['win_120d'])}**、均收益 **{_pct(d_sb['avg_120d'], 2, True)}**（低于无条件深跌 {_pct(d_un['win_120d'])} / {_pct(d_un['avg_120d'], 2, True)}）。"
        f"慢跌股中存在大量基本面持续恶化标的；必须把「全市场估值赔率（ERP/破净）+ 大盘深跌周期」放在第一层，且仍需防范类似 `2018-06..2018-09`（中位 MDD {_pct(dip_2018.get('med_mdd'))}）的熊市中途过早左侧入场风险。"
    )
    b_roll_pf = bottom_rolling.oos_metrics.get("profit_factor")
    b_exp_pf = b_full.oos_metrics.get("profit_factor")
    roll_note = (
        f"同时 6 年滚动窗口（`bottom_rolling`）与全历史扩展窗口取得高度一致的结果（PF {_num(b_roll_pf)} vs {_num(b_exp_pf)}，胜率 {_pct(bottom_rolling.oos_metrics.get('win_rate'))}，组合 MDD {_pct(bottom_rolling.oos_metrics.get('max_drawdown'))}）。"
        if b_roll_pf is not None and b_exp_pf is not None and abs(b_roll_pf - b_exp_pf) <= 0.25
        else f"同时 6 年滚动窗口（`bottom_rolling`，PF {_num(b_roll_pf)}）弱于全历史扩展窗口（PF {_num(b_exp_pf)}），表明 A 股估值底参数需跨完整牛熊周期校准。"
    )
    lines.append(
        f"4. **无估值纯量价抄底（`bottom_resonance_ohlcv`）明显弱于估值+量价共振**："
        f"在指数+茅台历史重算上，纯量价抄底 60d 胜率仅 {_pct((b_ohlcv.event_summary.get('horizons') or {}).get('60d', {}).get('win_rate'))}、期望 **{_pct(b_ohlcv.oos_metrics.get('expectancy'), 2, True)}**、PF **{_num(b_ohlcv.oos_metrics.get('profit_factor'))}**（弱于引入 PIT 估值后的 60d 胜率 {_pct(b_full_h60.get('win_rate'))} / 期望 {_pct(b_full.oos_metrics.get('expectancy'), 2, True)} / PF {_num(b_full.oos_metrics.get('profit_factor'))}）；{roll_note}"
    )
    lines.append(
        f"5. **缠论 `ZG/笔` 作为硬性过滤门槛的消融检验（`swing_resonance_chan`）**："
        f"在短线突破共振上叠加 `chan_pos` & `chan_dir==1` 后，交易笔数由 {s_bo.oos_metrics.get('n')} 压缩至 **{s_chan.oos_metrics.get('n')}**，组合 MDD 压至 **{_pct(s_chan.oos_metrics.get('max_drawdown'))}**，"
        f"但单笔胜率（{_pct(s_chan.oos_metrics.get('win_rate'))} vs {_pct(s_bo.oos_metrics.get('win_rate'))}）与 PF（**{_num(s_chan.oos_metrics.get('profit_factor'))}** vs {_num(s_bo.oos_metrics.get('profit_factor'))}）并未高于不加缠论过滤的突破共振。"
        f"**结论**：缠论中枢 `ZG/ZD` 更适合作为**页面支撑/压力参考价位与结构诊断说明**，不宜作为短线突破的硬性一票否决过滤。"
    )
    lines.append(
        "6. **事后调参披露与样本边界**：初版测试发现 2.0×ATR 紧止损+保本移动止损会在 A 股高噪日线中被频繁扫损（止损率 >50%）并截断趋势右尾，随后事后放宽至 3.0–4.0×ATR 尾部止损——该调整本身构成对 2012–2026 历史段的信息使用，故本报告按红队规范降级为**探索性历史重算**。另需透明披露：日线核心池仅含 7 个 A 股宽基指数 + 贵州茅台（8 标的），短线波段尚未在全市场 5,000 只个股日线上重跑。"
    )
    lines.append("")

    # 9. Exact Website-Ready Parameters (Stage 4 handoff)
    lines.append("## 9. 历史重算冻结参考参数与双层联动契约（仅供诊断与条件触发参考）")
    lines.append("")
    lines.append("以下 JSON 为基于全历史截止 2026-10-23 的探索性历史重算参考参数（**不代表干净样本外或校准胜率承诺**）：")
    lines.append("")
    lines.append("```json")
    lines.append(json.dumps(website_params, ensure_ascii=False, indent=2))
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Stage 3B Walk-Forward Multi-Factor Strategy Engine")
    parser.add_argument("--oos-start", type=int, default=2012)
    parser.add_argument("--oos-end", type=int, default=2026)
    parser.add_argument("--out", type=Path, default=ROOT / "reports" / "multifactor_wf_v1.md")
    args = parser.parse_args()

    summary = run_all(oos_start=args.oos_start, oos_end=args.oos_end, out_report=args.out)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
