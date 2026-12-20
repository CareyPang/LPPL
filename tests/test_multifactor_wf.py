"""Comprehensive unit tests for Stage 3B Walk-Forward Multi-Factor Strategy Engine.

Covers:
  1. Bit-identical anti-lookahead invariance (truncation & adversarial future shock)
  2. Strict T+1 execution, limit-up/down lockouts, staged TP, stop-loss & 0.3% cost math
  3. Walk-Forward train/test isolation & label maturity guard (OHLCV & Dip Panel)
  4. Strategy signal invariants, slow-bleed vs panic classifier, convexity, metrics & website contract
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from research.strategy.multifactor_wf import (
    TradeConfig,
    align_context_pit,
    align_index_benchmark_to_dates,
    block_bootstrap_ci,
    classify_two_layer_state,
    cluster_signal_episodes,
    compute_index_forward_returns,
    compute_multifactor_features,
    load_ohlcv_parquet,
    load_valuation_pit,
    redteam_cluster_audit,
    signal_bottom_baseline_dd,
    signal_bottom_resonance_full,
    signal_bottom_resonance_ohlcv,
    signal_swing_baseline_breakout,
    signal_swing_resonance_breakout,
    signal_swing_resonance_chan,
    signal_swing_resonance_pullback,
    signal_top_resonance_full,
    signal_top_resonance_ohlcv,
    simulate_long_trades,
    simulate_top_defense,
    summarize_trade_metrics,
    walk_forward_bottom_strategy,
    walk_forward_dip_panel,
    walk_forward_swing_strategy,
    walk_forward_top_strategy,
)

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# Synthetic deterministic fixtures (purely local, zero network)
# ---------------------------------------------------------------------------


def _make_synthetic_ohlcv(
    n: int = 1600,
    start: str = "2014-01-02",
    seed: int = 42,
    drift: float = 0.00025,
    vol: float = 0.016,
) -> pd.DataFrame:
    """Create a realistic synthetic multi-cycle OHLCV series with booms, crashes & recoveries."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range(start, periods=n)
    t = np.arange(n, dtype=float)
    # Multi-year boom-bust cycle overlaid with noise so all strategies trigger naturally
    cycle = 0.35 * np.sin(2.0 * np.pi * t / 360.0) + 0.15 * np.sin(2.0 * np.pi * t / 110.0)
    shocks = rng.normal(drift, vol, size=n)
    log_close = np.log(100.0) + np.cumsum(shocks) + cycle
    close = np.exp(log_close)
    prev_close = np.concatenate([[close[0]], close[:-1]])
    open_ = prev_close * np.exp(rng.normal(0.0, 0.004, size=n))
    spread = np.abs(rng.normal(0.012, 0.006, size=n)) + 0.003
    high = np.maximum(open_, close) * (1.0 + spread)
    low = np.minimum(open_, close) * (1.0 - spread)
    volume = np.exp(rng.normal(15.0, 0.35, size=n)) * (1.0 + 4.0 * np.abs(shocks))
    amount = volume * close
    return pd.DataFrame(
        {
            "date": dates.strftime("%Y-%m-%d"),
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "amount": amount,
        }
    )


def _make_synthetic_valuation(dates: pd.Series, close: pd.Series) -> pd.DataFrame:
    """Create a deterministic causal valuation proxy (inverse of relative price level)."""
    rank = close.rolling(250, min_periods=40).rank(pct=True)
    erp_pct = (1.0 - rank).clip(0.01, 0.99)
    pbn_pct = (1.0 - rank * 0.9).clip(0.01, 0.99)
    return pd.DataFrame(
        {
            "date": dates.values,
            "erp": 0.02 + 0.05 * erp_pct,
            "erp_pct": erp_pct,
            "pbn_ratio": 0.02 + 0.12 * pbn_pct,
            "pbn_pct": pbn_pct,
        }
    )


def _assert_row_bit_identical(row_a: pd.Series, row_b: pd.Series, label: str = "") -> None:
    diffs = []
    for col in row_a.index:
        a = row_a[col]
        b = row_b[col]
        if isinstance(a, (float, np.floating)):
            if np.isnan(a) and np.isnan(b):
                continue
            if a != b:
                diffs.append(f"{col}: {a!r} != {b!r}")
        elif a != b:
            diffs.append(f"{col}: {a!r} != {b!r}")
    assert not diffs, f"Lookahead detected ({label}): {diffs[:8]}"


# ---------------------------------------------------------------------------
# 1. Anti-Lookahead Invariance Tests
# ---------------------------------------------------------------------------


class TestAntiLookahead:
    def test_truncation_bit_identical_features_and_signals(self) -> None:
        stock = _make_synthetic_ohlcv(n=700, seed=101)
        mkt = _make_synthetic_ohlcv(n=700, seed=202)
        val = _make_synthetic_valuation(mkt["date"], mkt["close"])
        breadth = pd.DataFrame(
            {
                "date": mkt["date"],
                "red": np.linspace(0.3, 0.7, len(mkt)),
                "P20": np.linspace(0.2, 0.8, len(mkt)),
                "lu": np.full(len(mkt), 40.0),
                "ld": np.full(len(mkt), 5.0),
            }
        )

        full = compute_multifactor_features(stock, market_ohlcv=mkt, valuation_df=val, breadth_df=breadth)
        full_sigs = {
            "top_ohlcv": signal_top_resonance_ohlcv(full, {"dist_th": 0.15, "runup_th": 0.30})[0],
            "top_full": signal_top_resonance_full(full, {"dist_th": 0.15, "runup_th": 0.30, "erp_max": 0.35})[0],
            "bot_ohlcv": signal_bottom_resonance_ohlcv(full, {"dd_th": -0.15, "mkt_dd_th": -0.10}),
            "bot_full": signal_bottom_resonance_full(full, {"dd_th": -0.15, "val_th": 0.60}),
            "sw_pb": signal_swing_resonance_pullback(full, {"vol_max": 1.10}),
            "sw_bo": signal_swing_resonance_breakout(full, {"dist_max": 0.09, "vol_min": 1.0}),
            "sw_chan": signal_swing_resonance_chan(full, {"dist_max": 0.09, "vol_min": 1.0}),
        }

        for t in (260, 400, 550, 680):
            cutoff = str(stock.iloc[t]["date"])
            trunc = compute_multifactor_features(
                stock.iloc[: t + 1].copy(),
                market_ohlcv=mkt[mkt["date"] <= cutoff].copy(),
                valuation_df=val[val["date"] <= cutoff].copy(),
                breadth_df=breadth[breadth["date"] <= cutoff].copy(),
            )
            _assert_row_bit_identical(full.iloc[t], trunc.iloc[t], label=f"trunc@{t}")

            trunc_sigs = {
                "top_ohlcv": signal_top_resonance_ohlcv(trunc, {"dist_th": 0.15, "runup_th": 0.30})[0],
                "top_full": signal_top_resonance_full(trunc, {"dist_th": 0.15, "runup_th": 0.30, "erp_max": 0.35})[0],
                "bot_ohlcv": signal_bottom_resonance_ohlcv(trunc, {"dd_th": -0.15, "mkt_dd_th": -0.10}),
                "bot_full": signal_bottom_resonance_full(trunc, {"dd_th": -0.15, "val_th": 0.60}),
                "sw_pb": signal_swing_resonance_pullback(trunc, {"vol_max": 1.10}),
                "sw_bo": signal_swing_resonance_breakout(trunc, {"dist_max": 0.09, "vol_min": 1.0}),
                "sw_chan": signal_swing_resonance_chan(trunc, {"dist_max": 0.09, "vol_min": 1.0}),
            }
            for k in full_sigs:
                assert bool(full_sigs[k][t]) == bool(trunc_sigs[k][t]), f"Signal {k} leaked at t={t}"

    def test_adversarial_future_corruption_zero_effect_on_past(self) -> None:
        stock = _make_synthetic_ohlcv(n=500, seed=7)
        mkt = _make_synthetic_ohlcv(n=500, seed=8)
        val = _make_synthetic_valuation(mkt["date"], mkt["close"])

        t = 350
        stock_bad = stock.copy()
        mkt_bad = mkt.copy()
        val_bad = val.copy()

        # Violently corrupt every bar strictly after t
        stock_bad.loc[t + 1 :, ["open", "high", "low", "close"]] *= 50.0
        stock_bad.loc[t + 1 :, ["volume", "amount"]] = 1e15
        mkt_bad.loc[t + 1 :, ["open", "high", "low", "close"]] *= 0.02
        val_bad.loc[t + 1 :, ["erp_pct", "pbn_pct"]] = 0.999

        f_clean = compute_multifactor_features(stock, market_ohlcv=mkt, valuation_df=val)
        f_bad = compute_multifactor_features(stock_bad, market_ohlcv=mkt_bad, valuation_df=val_bad)

        for idx in (260, 300, t):
            _assert_row_bit_identical(f_clean.iloc[idx], f_bad.iloc[idx], label=f"corrupt@{idx}")

    def test_align_context_pit_lag_semantics(self) -> None:
        target = pd.Series(["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07"])
        ctx = pd.DataFrame(
            {
                "date": ["2020-01-02", "2020-01-06"],
                "val": [10.0, 20.0],
            }
        )
        aligned_lag0 = align_context_pit(target, ctx, ["val"], lag_days=0)["val"]
        assert np.array_equal(aligned_lag0, np.array([10.0, 10.0, 20.0, 20.0]))

        aligned_lag1 = align_context_pit(target, ctx, ["val"], lag_days=1)["val"]
        assert np.isnan(aligned_lag1[0])
        assert np.array_equal(aligned_lag1[1:], np.array([10.0, 10.0, 20.0]))

    def test_real_repo_dataset_truncation_bit_identical(self) -> None:
        sh_path = ROOT / "data" / "frozen" / "v20261104" / "sh000001_qfq.parquet"
        mt_path = ROOT / "data" / "frozen" / "v20261104" / "sh600519_qfq.parquet"
        val_path = ROOT / "data" / "market" / "bottom_valuation_series.csv"
        if not (sh_path.exists() and mt_path.exists() and val_path.exists()):
            pytest.skip("Local frozen dataset not present")

        # Test on a 900-row slice of real sh600519 + sh000001 + valuation for fast CI execution
        sh = load_ohlcv_parquet(sh_path).tail(1000).reset_index(drop=True)
        mt = load_ohlcv_parquet(mt_path).tail(900).reset_index(drop=True)
        val = load_valuation_pit(val_path)

        full = compute_multifactor_features(mt, market_ohlcv=sh, valuation_df=val)
        t = 600
        cutoff = str(mt.iloc[t]["date"])
        trunc = compute_multifactor_features(
            mt.iloc[: t + 1].copy(),
            market_ohlcv=sh[sh["date"] <= cutoff].copy(),
            valuation_df=val[val["date"] <= cutoff].copy(),
        )
        _assert_row_bit_identical(full.iloc[t], trunc.iloc[t], label=f"real_sh600519@{cutoff}")


# ---------------------------------------------------------------------------
# 2. T+1 Execution & Exact 0.3% Round-Trip Cost Accounting Tests
# ---------------------------------------------------------------------------


class TestTPlus1AndCost:
    def _flat_bars(self, n: int = 30, price: float = 100.0) -> pd.DataFrame:
        dates = pd.bdate_range("2022-01-03", periods=n).strftime("%Y-%m-%d")
        return pd.DataFrame(
            {
                "date": dates,
                "open": np.full(n, price),
                "high": np.full(n, price),
                "low": np.full(n, price),
                "close": np.full(n, price),
                "atr14": np.full(n, 2.0),
                "prev_low_20": np.full(n, price * 0.9),
            }
        )

    def test_exact_round_trip_cost_on_flat_trade(self) -> None:
        bars = self._flat_bars(n=25, price=100.0)
        sig = np.zeros(len(bars), dtype=bool)
        sig[5] = True  # signal bar 5 -> enter bar 6 open -> time exit bar 15 close

        cfg = TradeConfig(max_hold=10, round_trip_cost=0.003, stop_atr_mult=None, tp_atr_mult=None)
        trades, eq = simulate_long_trades(bars, sig, cfg, symbol="TEST")

        assert len(trades) == 1
        tr = trades.iloc[0]
        assert tr["signal_date"] == bars.iloc[5]["date"]
        assert tr["entry_date"] == bars.iloc[6]["date"]
        assert tr["exit_date"] == bars.iloc[15]["date"]
        assert tr["bars"] == 9
        expected_net = (1.0 - 0.0015) * (1.0 - 0.0015) - 1.0
        assert tr["gross_ret"] == pytest.approx(0.0, abs=1e-12)
        assert tr["net_ret"] == pytest.approx(expected_net, abs=1e-12)
        assert eq["nav"].iloc[-1] == pytest.approx(1.0 + expected_net, abs=1e-12)

    def test_t_plus_1_blocks_same_day_take_profit_and_defers_stop_to_next_open(self) -> None:
        bars = self._flat_bars(n=25, price=100.0)
        # Signal bar 5 -> enter bar 6 open = 100.0; ATR = 2.0 -> TP = 105.0, Stop = 96.0
        # On entry day bar 6: intraday spikes to 120 (MUST NOT trigger TP due to T+1!),
        # and closes at 95.0 (< stop 96.0 -> MUST trigger exit at bar 7 OPEN = 92.0!).
        bars.loc[6, "high"] = 120.0
        bars.loc[6, "close"] = 95.0
        bars.loc[7, "open"] = 92.0
        bars.loc[7, "close"] = 92.0

        sig = np.zeros(len(bars), dtype=bool)
        sig[5] = True
        cfg = TradeConfig(
            max_hold=10,
            round_trip_cost=0.003,
            stop_atr_mult=2.0,
            use_struct_stop=False,
            tp_atr_mult=2.5,
            tp_fraction=0.5,
        )
        trades, eq = simulate_long_trades(bars, sig, cfg, symbol="TEST")

        assert len(trades) == 1
        tr = trades.iloc[0]
        assert tr["tp_hit"] is np.bool_(False) or tr["tp_hit"] is False
        assert tr["stopped"] is np.bool_(True) or tr["stopped"] is True
        assert tr["entry_date"] == bars.iloc[6]["date"]
        assert tr["exit_date"] == bars.iloc[7]["date"]
        assert tr["exit_px"] == pytest.approx(92.0)
        expected_net = (92.0 / 100.0) * (1.0 - 0.0015) * (1.0 - 0.0015) - 1.0
        assert tr["net_ret"] == pytest.approx(expected_net, abs=1e-12)
        assert eq["nav"].iloc[-1] == pytest.approx(1.0 + expected_net, abs=1e-12)

    def test_staged_tp_and_breakeven_trail_exact_math(self) -> None:
        bars = self._flat_bars(n=25, price=100.0)
        # Signal bar 5 -> entry bar 6 open = 100.0, ATR = 2.0 -> TP1 = 105.0, initial stop = 96.0
        # Bar 7 (T+1 satisfied): high reaches 106.0 -> fills 50% at 105.0, stop raised to breakeven 100.0
        bars.loc[7, "open"] = 102.0
        bars.loc[7, "high"] = 106.0
        bars.loc[7, "close"] = 104.0
        # Bar 8: closes at 99.0 (< breakeven stop 100.0) -> remaining 50% exits at bar 9 open = 98.0
        bars.loc[8, "close"] = 99.0
        bars.loc[9, "open"] = 98.0
        bars.loc[9, "close"] = 98.0

        sig = np.zeros(len(bars), dtype=bool)
        sig[5] = True
        cfg = TradeConfig(
            max_hold=15,
            round_trip_cost=0.003,
            stop_atr_mult=2.0,
            use_struct_stop=False,
            tp_atr_mult=2.5,
            tp_fraction=0.5,
            trail_breakeven_after_tp=True,
        )
        trades, eq = simulate_long_trades(bars, sig, cfg, symbol="TEST")
        assert len(trades) == 1
        tr = trades.iloc[0]
        assert bool(tr["tp_hit"]) is True
        assert bool(tr["stopped"]) is True
        assert tr["exit_date"] == bars.iloc[9]["date"]
        avg_exit = 0.5 * 105.0 + 0.5 * 98.0
        expected_net = (avg_exit / 100.0) * (1.0 - 0.0015) * (1.0 - 0.0015) - 1.0
        assert tr["net_ret"] == pytest.approx(expected_net, abs=1e-12)
        assert eq["nav"].iloc[-1] == pytest.approx(1.0 + expected_net, abs=1e-12)

    def test_limit_up_skips_entry_and_limit_down_defers_stop(self) -> None:
        bars = self._flat_bars(n=25, price=100.0)
        # Signal bar 5, bar 6 opens at +10% limit-up (110.0) -> MUST skip entry
        bars.loc[6, "open"] = 110.0
        bars.loc[6, "high"] = 110.0
        bars.loc[6, "close"] = 110.0
        # Signal bar 10, bar 11 opens at 100.0 (normal) -> enters; closes at 95 (< stop 96)
        bars.loc[10, "close"] = 100.0
        bars.loc[11, "open"] = 100.0
        bars.loc[11, "close"] = 95.0
        # Bar 12 opens at -10% limit-down (85.5 = 95 * 0.9) -> MUST defer exit to bar 13 open = 84.0
        bars.loc[12, "open"] = 85.5
        bars.loc[12, "low"] = 85.5
        bars.loc[12, "close"] = 85.5
        bars.loc[13, "open"] = 84.0
        bars.loc[13, "close"] = 84.0

        sig = np.zeros(len(bars), dtype=bool)
        sig[5] = True
        sig[10] = True
        cfg = TradeConfig(
            max_hold=10,
            round_trip_cost=0.003,
            stop_atr_mult=2.0,
            use_struct_stop=False,
            tp_atr_mult=None,
            limit_pct=0.10,
        )
        trades, _ = simulate_long_trades(bars, sig, cfg, symbol="LIMIT_TEST")
        assert len(trades) == 1
        assert trades.iloc[0]["signal_date"] == bars.iloc[10]["date"]
        assert trades.iloc[0]["exit_date"] == bars.iloc[13]["date"]
        assert trades.iloc[0]["exit_px"] == pytest.approx(84.0)

    def test_top_defense_t_plus_1_crash_avoidance(self) -> None:
        n = 40
        dates = pd.bdate_range("2022-01-03", periods=n).strftime("%Y-%m-%d")
        prices = np.full(n, 100.0)
        prices[10:25] = 75.0  # 25% crash during cash-out window
        prices[25:] = 80.0
        df = pd.DataFrame(
            {
                "date": dates,
                "open": prices,
                "high": prices,
                "low": prices,
                "close": prices,
                "ma20": np.where(np.arange(n) < 25, 100.0, 78.0),
                "vol_expansion": np.full(n, 1.0),
                "dd_250d": np.full(n, -0.22),
                "omori_cooled": np.full(n, True),
            }
        )
        alert = np.zeros(n, dtype=bool)
        alert[8] = True  # exits at bar 9 open = 100.0 (before crash at bar 10!)
        armed = alert.copy()

        eps, eq = simulate_top_defense(df, alert, armed, cooldown=10, reentry_mode="ma20_cool", round_trip_cost=0.003)
        assert len(eps) == 1
        assert eps.iloc[0]["entry_date"] == dates[9]
        assert eps.iloc[0]["entry_px"] == pytest.approx(100.0)
        assert eps.iloc[0]["exit_px"] == pytest.approx(80.0)
        expected_saved = (100.0 / 80.0) * (1.0 - 0.0015) * (1.0 - 0.0015) - 1.0
        assert eps.iloc[0]["net_ret"] == pytest.approx(expected_saved, abs=1e-12)
        assert eq["nav"].iloc[-1] > eq["bh_nav"].iloc[-1]


# ---------------------------------------------------------------------------
# 3. Walk-Forward Train/Test Isolation & Maturity Guard Tests
# ---------------------------------------------------------------------------


class TestWalkForwardIsolation:
    def test_final_oos_year_perturbation_cannot_change_selected_params(self) -> None:
        """Corrupting year Y prices MUST NOT alter year Y's frozen params or prior OOS years."""
        raw_a = _make_synthetic_ohlcv(n=2100, start="2013-01-02", seed=11)
        raw_b = _make_synthetic_ohlcv(n=2100, start="2013-01-02", seed=22)
        val = _make_synthetic_valuation(raw_a["date"], raw_a["close"])

        # Corrupt strictly the final year (2020) in both assets
        raw_a_mod = raw_a.copy()
        raw_b_mod = raw_b.copy()
        mask_2020 = raw_a_mod["date"] >= "2020-01-01"
        raw_a_mod.loc[mask_2020, ["open", "high", "low", "close"]] *= 3.5
        raw_b_mod.loc[mask_2020, ["open", "high", "low", "close"]] *= 0.25

        f_clean = {
            "A": compute_multifactor_features(raw_a, market_ohlcv=raw_a, valuation_df=val),
            "B": compute_multifactor_features(raw_b, market_ohlcv=raw_a, valuation_df=val),
        }
        f_mod = {
            "A": compute_multifactor_features(raw_a_mod, market_ohlcv=raw_a_mod, valuation_df=val),
            "B": compute_multifactor_features(raw_b_mod, market_ohlcv=raw_a_mod, valuation_df=val),
        }

        for wf_fn, kwargs in [
            (walk_forward_swing_strategy, {"variant": "resonance_breakout"}),
            (walk_forward_bottom_strategy, {"variant": "resonance_ohlcv"}),
            (walk_forward_top_strategy, {"variant": "resonance_ohlcv"}),
        ]:
            res_clean = wf_fn(f_clean, mode="expanding", min_train_years=4, oos_start_year=2018, oos_end_year=2020, **kwargs)
            res_mod = wf_fn(f_mod, mode="expanding", min_train_years=4, oos_start_year=2018, oos_end_year=2020, **kwargs)
            # All OOS years' selected parameters (including 2020!) MUST be identical
            assert res_clean.selected_params_by_year == res_mod.selected_params_by_year
            # Prior OOS years' metrics (2018, 2019) MUST be unaffected by 2020 shock
            assert res_clean.year_by_year["2018"] == res_mod.year_by_year["2018"]

    def test_training_max_exit_date_blocks_immature_trades(self) -> None:
        dates = pd.bdate_range("2020-12-15", periods=25).strftime("%Y-%m-%d")
        bars = pd.DataFrame(
            {
                "date": dates,
                "open": np.full(25, 100.0),
                "high": np.full(25, 100.0),
                "low": np.full(25, 100.0),
                "close": np.full(25, 100.0),
                "atr14": np.full(25, 2.0),
                "prev_low_20": np.full(25, 90.0),
            }
        )
        sig = np.zeros(25, dtype=bool)
        sig[5] = True  # signal 2020-12-22, 10-day hold exits in Jan 2021!
        cfg = TradeConfig(max_hold=10, round_trip_cost=0.003, stop_atr_mult=None, tp_atr_mult=None)

        tr_unrestricted, _ = simulate_long_trades(bars, sig, cfg, symbol="X")
        assert len(tr_unrestricted) == 1
        assert tr_unrestricted.iloc[0]["exit_date"] > "2020-12-31"

        tr_guarded, _ = simulate_long_trades(bars, sig, cfg, symbol="X", max_exit_date="2020-12-31")
        assert tr_guarded.empty

    def test_dip_panel_maturity_guard_prevents_cross_year_label_leak(self) -> None:
        mkt = _make_synthetic_ohlcv(n=1800, start="2010-01-04", seed=33)
        val = _make_synthetic_valuation(mkt["date"], mkt["close"])
        mkt_feats = compute_multifactor_features(mkt, market_ohlcv=mkt, valuation_df=val)

        # Synthetic dip panel spanning 2011-2015 with explicit known120 dates
        rng = np.random.default_rng(99)
        rows = []
        valid_dates = mkt["date"].iloc[300:1400].tolist()
        for i in range(600):
            idx = int(rng.integers(0, len(valid_dates) - 130))
            sdate = valid_dates[idx]
            k60 = valid_dates[idx + 60]
            k120 = valid_dates[idx + 120]
            rows.append(
                {
                    "sym": f"sz00{i % 50:04d}",
                    "sig_date": sdate,
                    "known60": k60,
                    "known120": k120,
                    "age": float(rng.integers(20, 120)),
                    "rv20": float(rng.uniform(0.25, 0.85)),
                    "r60": float(rng.normal(0.04, 0.15)),
                    "r120": float(rng.normal(0.06, 0.20)),
                    "mdd120": float(-abs(rng.normal(0.15, 0.08))),
                    "delisted": False,
                }
            )
        dip = pd.DataFrame(rows)

        # Corrupt r120 ONLY for events whose sig_date <= 2013-12-31 but known120 > 2013-12-31!
        dip_corrupt = dip.copy()
        immature_2013 = (dip_corrupt["sig_date"] <= "2013-12-31") & (dip_corrupt["known120"] > "2013-12-31")
        assert immature_2013.any()
        dip_corrupt.loc[immature_2013, "r120"] = 999.0

        res_clean = walk_forward_dip_panel(dip, mkt_feats, val, variant="resonance_full", oos_start_year=2014, oos_end_year=2014)
        res_corrupt = walk_forward_dip_panel(dip_corrupt, mkt_feats, val, variant="resonance_full", oos_start_year=2014, oos_end_year=2014)
        assert res_clean["selected_params_by_year"]["2014"] == res_corrupt["selected_params_by_year"]["2014"]

    def test_rolling_mode_executes_cleanly(self) -> None:
        raw = _make_synthetic_ohlcv(n=2100, start="2013-01-02", seed=55)
        val = _make_synthetic_valuation(raw["date"], raw["close"])
        f = {"S": compute_multifactor_features(raw, market_ohlcv=raw, valuation_df=val)}
        res = walk_forward_swing_strategy(
            f,
            variant="resonance_pullback",
            mode="rolling",
            min_train_years=4,
            rolling_years=4,
            oos_start_year=2018,
            oos_end_year=2020,
        )
        assert res.mode == "rolling"
        assert set(res.selected_params_by_year.keys()) == {"2018", "2019", "2020"}


# ---------------------------------------------------------------------------
# 4. Strategy Signal Invariants, Factor Math & Website Handoff Tests
# ---------------------------------------------------------------------------


class TestStrategyInvariants:
    def test_resonance_signals_obey_strict_gating_invariants(self) -> None:
        stock = _make_synthetic_ohlcv(n=900, seed=77)
        mkt = _make_synthetic_ohlcv(n=900, seed=88)
        val = _make_synthetic_valuation(mkt["date"], mkt["close"])
        feats = compute_multifactor_features(stock, market_ohlcv=mkt, valuation_df=val)

        # 1. Top resonance never fires while close >= ma20
        top_sig, top_armed = signal_top_resonance_full(feats, {"dist_th": 0.15, "runup_th": 0.30, "erp_max": 0.40})
        assert not (top_sig & feats["above_ma20"].to_numpy()).any()
        assert (top_sig <= top_armed).all()

        # 2. Bottom resonance never fires while Omori aftershock is active or below MA20
        bot_sig = signal_bottom_resonance_full(feats, {"dd_th": -0.15, "val_th": 0.50})
        assert not (bot_sig & feats["omori_active"].to_numpy()).any()
        assert not (bot_sig & (~feats["above_ma20"].to_numpy())).any()

        # 3. Swing resonance strictly respects mid-term market & asset MA60 gates, and Chan is a subset of breakout
        sw_pb = signal_swing_resonance_pullback(feats, {"vol_max": 1.15})
        sw_bo = signal_swing_resonance_breakout(feats, {"dist_max": 0.10, "vol_min": 1.0})
        sw_ch = signal_swing_resonance_chan(feats, {"dist_max": 0.10, "vol_min": 1.0, "chan_mode": "above_zg"})
        assert not (sw_pb & (~feats["mkt_above_ma60"].to_numpy())).any()
        assert not (sw_bo & (~feats["mkt_above_ma60"].to_numpy())).any()
        assert (sw_ch <= sw_bo).all()
        assert (sw_bo <= signal_swing_baseline_breakout(feats, {})).all()
        assert (bot_sig <= signal_bottom_baseline_dd(feats, {"dd_th": -0.15})).all()

    def test_log_convexity_and_fall_type_classifier(self) -> None:
        n = 320
        dates = pd.bdate_range("2020-01-02", periods=n).strftime("%Y-%m-%d")
        t = np.linspace(0.0, 1.0, n)

        # Pure super-exponential parabola -> positive convexity
        accel_close = 100.0 * np.exp(0.8 * t * t)
        df_accel = pd.DataFrame(
            {"date": dates, "open": accel_close, "high": accel_close * 1.01, "low": accel_close * 0.99, "close": accel_close, "volume": np.full(n, 1e6)}
        )
        fa = compute_multifactor_features(df_accel)
        assert fa["log_convexity_60"].iloc[-1] > 0.0
        assert fa["fall_type"].iloc[-1] == "none"

        # Fast panic crash (-25% in 15 bars after flat plateau) -> "panic"
        panic_close = np.full(n, 100.0)
        panic_close[-15:] = np.linspace(100.0, 72.0, 15)
        df_panic = pd.DataFrame(
            {"date": dates, "open": panic_close, "high": panic_close * 1.005, "low": panic_close * 0.995, "close": panic_close, "volume": np.full(n, 1e6)}
        )
        fp = compute_multifactor_features(df_panic)
        assert fp["fall_type"].iloc[-1] == "panic"

        # Protracted low-vol slow bleed (-22% over 140 bars) -> "slow_bleed"
        bleed_close = np.full(n, 100.0)
        bleed_close[-140:] = np.linspace(100.0, 78.0, 140)
        df_bleed = pd.DataFrame(
            {"date": dates, "open": bleed_close, "high": bleed_close * 1.002, "low": bleed_close * 0.998, "close": bleed_close, "volume": np.full(n, 1e6)}
        )
        fb = compute_multifactor_features(df_bleed)
        assert fb["fall_type"].iloc[-1] == "slow_bleed"

    def test_summarize_trade_metrics_exact_numbers(self) -> None:
        df = pd.DataFrame(
            {
                "net_ret": [0.10, -0.05, 0.20, -0.05],
                "bars": [10, 5, 15, 6],
                "stopped": [False, True, False, True],
                "tp_hit": [True, False, True, False],
            }
        )
        m = summarize_trade_metrics(df)
        assert m["n"] == 4
        assert m["win_rate"] == pytest.approx(0.50)
        assert m["avg_win"] == pytest.approx(0.15)
        assert m["avg_loss"] == pytest.approx(-0.05)
        assert m["payoff_ratio"] == pytest.approx(3.0)
        assert m["expectancy"] == pytest.approx(0.05)
        assert m["profit_factor"] == pytest.approx(3.0)
        assert m["stop_rate"] == pytest.approx(0.50)
        assert m["tp_rate"] == pytest.approx(0.50)

    def test_classify_two_layer_state_contract(self) -> None:
        raw = _make_synthetic_ohlcv(n=350, seed=19)
        val = _make_synthetic_valuation(raw["date"], raw["close"])
        feats = compute_multifactor_features(raw, market_ohlcv=raw, valuation_df=val)
        snap = classify_two_layer_state(feats.iloc[-1])
        assert snap["evidence"] == "walk_forward"
        assert set(snap.keys()) == {"asof", "mid_term", "short_term", "resonance_signals", "risk_levels", "evidence"}
        assert snap["mid_term"]["market_regime"] in {"bull", "range", "bear"}
        assert snap["short_term"]["chan_pos"] in {"above", "inside", "below", "none"}
        assert isinstance(snap["resonance_signals"]["top_escape_signal"], bool)
        assert isinstance(snap["resonance_signals"]["bottom_reentry_signal"], bool)
        assert isinstance(snap["resonance_signals"]["swing_regime_gate_open"], bool)


# ---------------------------------------------------------------------------
# 5. Red-Team Statistical Audit Tests (Episode Clustering, Bootstrap, Benchmarks)
# ---------------------------------------------------------------------------


class TestRedTeamClusterAudit:
    def test_cluster_signal_episodes_exact_gap_boundary(self) -> None:
        # Unsorted dates with exact 60-day gap (same episode) vs 61-day gap (new episode)
        df = pd.DataFrame(
            {
                "sig_date": [
                    "2022-07-02",  # 61 days after 2022-05-02 -> episode 2
                    "2022-03-03",  # episode 1 start
                    "2022-05-02",  # exactly 60 days after 2022-03-03 -> still episode 1
                    "2022-07-05",  # 3 days after 2022-07-02 -> still episode 2
                    "2023-01-10",  # >60 days -> episode 3
                ],
                "val": [4, 1, 2, 5, 6],
            }
        )
        clustered = cluster_signal_episodes(df, date_col="sig_date", gap_days=60)
        assert list(clustered["episode_id"]) == [1, 1, 2, 2, 3]
        assert list(clustered["sig_date"]) == [
            "2022-03-03",
            "2022-05-02",
            "2022-07-02",
            "2022-07-05",
            "2023-01-10",
        ]

        # Empty DataFrame handled cleanly
        empty_c = cluster_signal_episodes(pd.DataFrame(columns=["sig_date"]), date_col="sig_date", gap_days=60)
        assert empty_c.empty
        assert "episode_id" in empty_c.columns

    def test_monthly_block_bootstrap_90_ci_determinism_and_bounds(self) -> None:
        df = pd.DataFrame(
            {
                "month": ["2018-07"] * 10 + ["2022-04"] * 10 + ["2024-02"] * 10,
                "ret": [-0.05] * 10 + [0.15] * 10 + [0.10] * 10,
            }
        )
        ci1 = block_bootstrap_ci(df, block_col="month", ret_col="ret", n_boot=1000, ci_level=0.90, seed=123)
        ci2 = block_bootstrap_ci(df, block_col="month", ret_col="ret", n_boot=1000, ci_level=0.90, seed=123)
        assert ci1 == ci2
        assert ci1["n_blocks"] == 3
        # With 3 equal-size blocks (0%, 100%, 100% WR), pooled & vote CIs match and span [0.0, 1.0] or [0.3333, 1.0]
        assert 0.0 <= ci1["pooled_wr_ci"][0] <= ci1["pooled_wr_ci"][1] <= 1.0
        assert ci1["pooled_wr_ci"][0] <= 0.34 and ci1["pooled_wr_ci"][1] == pytest.approx(1.0)
        assert ci1["pooled_ret_ci"][0] < ci1["pooled_ret_ci"][1]

    def test_daily_vote_weighting_removes_cross_sectional_burst_bias(self) -> None:
        # Day 1 has 10 simultaneous winning stocks (+10%), Day 2 has 1 losing stock (-10%)
        # Raw WR = 10/11 (90.9%), Daily-Vote WR = 50.0%, Daily-Vote mean = 0.0%
        df = pd.DataFrame(
            {
                "sig_date": ["2022-04-27"] * 10 + ["2022-04-28"],
                "net_r60": [0.10] * 10 + [-0.10],
            }
        )
        audit = redteam_cluster_audit(
            df,
            date_col="sig_date",
            primary_ret_col="net_r60",
            ret60_col="net_r60",
            gap_days=60,
            n_boot=200,
            seed=7,
        )
        assert audit["n_signals"] == 11
        assert audit["n_unique_days"] == 2
        assert audit["n_episodes"] == 1
        assert audit["raw"]["win_rate"] == pytest.approx(10.0 / 11.0, abs=1e-4)
        assert audit["daily_vote"]["vote_wr"] == pytest.approx(0.50, abs=1e-4)
        assert audit["daily_vote"]["vote_mean_ret"] == pytest.approx(0.0, abs=1e-5)

    def test_same_day_index_benchmark_t_plus_1_alignment(self) -> None:
        n = 160
        dates = pd.bdate_range("2020-01-02", periods=n).strftime("%Y-%m-%d")
        # Monotonic linear price ramp: open == close == 100 + i
        px = 100.0 + np.arange(n, dtype=np.float64)
        idx_df = pd.DataFrame({"date": dates, "open": px, "close": px})
        fwd = compute_index_forward_returns(idx_df, horizons=(60, 120), round_trip_cost=0.003)

        # Signal at bar 10 -> buy bar 11 open (111.0), exit bar 70 close (170.0)
        c_fac = (1.0 - 0.0015) ** 2
        expected_60 = (170.0 / 111.0) * c_fac - 1.0
        expected_120 = (230.0 / 111.0) * c_fac - 1.0
        assert fwd.loc[10, "idx_ret_60d"] == pytest.approx(expected_60, abs=1e-12)
        assert fwd.loc[10, "idx_ret_120d"] == pytest.approx(expected_120, abs=1e-12)

        # Strict causal alignment: query exact trading date + weekend date (maps backward <= 5d, never forward!)
        q_dates = pd.Series([dates[10], "2020-01-18"])  # 2020-01-18 is Saturday after Friday 2020-01-17 (bar 11)
        aligned = align_index_benchmark_to_dates(q_dates, fwd, cols=["idx_ret_60d"])
        assert aligned.loc[0, "idx_ret_60d"] == pytest.approx(expected_60, abs=1e-12)
        assert aligned.loc[1, "idx_ret_60d"] == pytest.approx(fwd.loc[11, "idx_ret_60d"], abs=1e-12)

    def test_redteam_audit_unfiltered_pool_and_sensitivity_slices(self) -> None:
        # Three macro episodes: 2018-07 (early bleed), 2022-04 (rebound), 2024-02 (rebound)
        sig_df = pd.DataFrame(
            {
                "sig_date": ["2018-07-02", "2018-07-02", "2022-04-27", "2024-02-05"],
                "net_r60": [-0.15, -0.05, 0.30, 0.20],
                "net_r120": [-0.10, 0.05, 0.25, 0.15],
                "mdd120": [-0.30, -0.20, -0.05, -0.08],
            }
        )
        unfilt_df = pd.DataFrame(
            {
                "sig_date": ["2018-07-02", "2018-07-02", "2018-07-02", "2022-04-27", "2024-02-05", "2021-01-04"],
                "net_r60": [-0.12, -0.08, 0.02, 0.28, 0.18, -0.20],
                "net_r120": [-0.05, 0.02, 0.04, 0.22, 0.12, -0.25],
                "mdd120": [-0.28, -0.22, -0.15, -0.06, -0.09, -0.35],
            }
        )
        audit = redteam_cluster_audit(
            sig_df,
            date_col="sig_date",
            primary_ret_col="net_r60",
            ret60_col="net_r60",
            ret120_col="net_r120",
            mdd_col="mdd120",
            unfiltered_df=unfilt_df,
            gap_days=60,
            n_boot=200,
            seed=99,
        )
        assert audit["n_episodes"] == 3
        assert audit["profitable_episodes"] == 2
        # Unfiltered same-day pool MUST exclude 2021-01-04 (only 5 matching rows across 3 signal dates)
        assert audit["unfiltered_same_day_benchmark"]["n_events"] == 5
        assert audit["unfiltered_same_day_benchmark"]["n_unique_days"] == 3
        # Ex-2022-04 & 2024-02 leaves only the two 2018-07 rows
        ex = audit["sensitivity_ex_2022_04_and_2024_02"]
        assert ex["n"] == 2
        assert ex["win_60d"] == pytest.approx(0.0)
        assert ex["mean_60d"] == pytest.approx(-0.10)
        # 2018-06..2018-09 early-entry slice captures exact MDD
        e18 = audit["sensitivity_2018_06_to_09"]
        assert e18["n"] == 2
        assert e18["med_mdd"] == pytest.approx(-0.25)
        assert e18["worst_mdd"] == pytest.approx(-0.30)

