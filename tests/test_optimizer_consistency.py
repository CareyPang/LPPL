"""Offline, deterministic unit tests for Stage 3A optimizer consistency & F2 profile identifiability.

Zero network calls and zero ``exchange_calendars`` dependency.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from research.features import lppls_rules, lppls_scan
from research.lppls import core
from scripts.audit_stock_math import exp_optimizer_consistency as mod


# ---------------------------------------------------------------------------
# 1. Bounds, PIT calendar helper, and rule-enrichment parity
# ---------------------------------------------------------------------------

def test_v2_bounds_match_lppls_scan_spec():
    bx = lppls_scan.BOXES["v2"]
    for n in (130, 250, 500):
        lo, hi = mod.v2_bounds(n)
        dt = float(n - 1)
        assert lo[0] == pytest.approx(dt + bx["tc"][0] * dt)
        assert hi[0] == pytest.approx(dt + bx["tc"][1] * dt)
        assert (lo[1], hi[1]) == pytest.approx(bx["m"])
        assert (lo[2], hi[2]) == pytest.approx(bx["w"])
    with pytest.raises(ValueError):
        mod.v2_bounds(4)


def test_resolve_trading_date_strict_pit_no_lookahead():
    cal = pd.DatetimeIndex(["2024-02-08", "2024-02-19", "2024-02-20"])
    # Target falls during Spring Festival closure -> maps strictly backward, never forward.
    assert mod.resolve_trading_date(cal, "2024-02-15") == pd.Timestamp("2024-02-08")
    # Exact trading day returns itself.
    assert mod.resolve_trading_date(cal, "2024-02-19") == pd.Timestamp("2024-02-19")
    # Target before calendar start raises.
    with pytest.raises(ValueError):
        mod.resolve_trading_date(cal, "2024-02-01")


def test_enrich_rules_matches_lppls_rules_on_boundaries():
    rows = [
        # Valid box & g_fco_standard (interior future tc)
        dict(n=250, tc=279.0, m=0.5, w=9.0, A=8.0, B=-0.5, C1=0.01, C2=0.0, sse=0.01, r2=0.95, y_std=0.2,
             pow_tc=279.0, pow_m=0.5, pow_B=-0.5, pow_sse=0.02),
        # Inside tc (ahead = -10): fails box (ahead < 0), may pass g_fco_standard
        dict(n=250, tc=239.0, m=0.5, w=9.0, A=8.0, B=-0.5, C1=0.01, C2=0.0, sse=0.01, r2=0.95, y_std=0.2,
             pow_tc=239.0, pow_m=0.5, pow_B=-0.5, pow_sse=0.02),
        # Boundary ahead = 90, m = 0.9, w = 13.0 -> box inclusive pass
        dict(n=250, tc=339.0, m=0.9, w=13.0, A=8.0, B=-0.5, C1=0.005, C2=0.0, sse=0.01, r2=0.95, y_std=0.2,
             pow_tc=339.0, pow_m=0.5, pow_B=-0.5, pow_sse=0.02),
        # Positive B -> fails both box and g_fco_standard
        dict(n=250, tc=279.0, m=0.5, w=9.0, A=8.0, B=0.1, C1=0.01, C2=0.0, sse=0.01, r2=0.95, y_std=0.2,
             pow_tc=279.0, pow_m=0.5, pow_B=0.1, pow_sse=0.02),
    ]
    raw = pd.DataFrame(rows)
    enriched = mod.enrich_rules(raw)

    raw_with_date = raw.assign(date=pd.Timestamp("2000-01-01"))
    ref_d = lppls_rules._derived(raw_with_date)
    ref_box = lppls_rules.rules(ref_d)["box"].to_numpy(bool)
    ref_std = lppls_rules.grid_rules(ref_d)["g_fco_standard"].to_numpy(bool)

    assert np.array_equal(enriched["box"].to_numpy(bool), ref_box)
    assert np.array_equal(enriched["g_fco_standard"].to_numpy(bool), ref_std)
    assert list(enriched["box"]) == [True, False, True, False]
    assert bool(enriched["g_fco_standard"].iloc[0]) is True
    assert bool(enriched["g_fco_standard"].iloc[3]) is False


# ---------------------------------------------------------------------------
# 2. F2 Contiguous Profile Interval Extraction
# ---------------------------------------------------------------------------

def test_extract_contiguous_interval_quadratic_accuracy_and_monotonicity():
    tcs = np.linspace(200.0, 300.0, 201)  # spacing 0.5
    tc0 = 250.0
    s0 = 2.0
    a = 0.005
    prof = s0 + a * (tcs - tc0) ** 2

    prev_w = -1.0
    for c in (0.01, 0.05, 0.10, 0.25):
        iv = mod.extract_contiguous_interval(tcs, prof, c)
        expected_half = math.sqrt(c * s0 / a)
        assert iv["tc_min"] == pytest.approx(tc0)
        assert iv["tc_lo"] == pytest.approx(tc0 - expected_half, abs=0.05)
        assert iv["tc_hi"] == pytest.approx(tc0 + expected_half, abs=0.05)
        assert iv["width"] == pytest.approx(2.0 * expected_half, abs=0.10)
        assert iv["clipped_lo"] is False
        assert iv["clipped_hi"] is False
        assert iv["multi_modal"] is False
        assert iv["width"] >= prev_w
        prev_w = iv["width"]


def test_extract_contiguous_interval_flat_profile_clips_full_span():
    tcs = np.linspace(200.0, 400.0, 41)
    prof = np.full_like(tcs, 1.5)
    iv = mod.extract_contiguous_interval(tcs, prof, c=0.05)
    assert iv["tc_lo"] == pytest.approx(200.0)
    assert iv["tc_hi"] == pytest.approx(400.0)
    assert iv["width"] == pytest.approx(200.0)
    assert iv["clipped_lo"] is True
    assert iv["clipped_hi"] is True
    assert iv["multi_modal"] is False


def test_extract_contiguous_interval_multimodal_and_anchor():
    tcs = np.array([0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0])
    # Two valleys at tc=10 (sse=1.0) and tc=50 (sse=1.02) separated by ridge at tc=30 (sse=2.0).
    prof = np.array([1.5, 1.0, 1.5, 2.0, 1.5, 1.02, 1.5])
    # At c=0.05 (thr=1.05), both valleys <= thr, ridge > thr.
    iv_global = mod.extract_contiguous_interval(tcs, prof, c=0.05)
    assert iv_global["tc_min"] == pytest.approx(10.0)
    assert iv_global["tc_lo"] > 0.0 and iv_global["tc_hi"] < 20.0
    assert iv_global["multi_modal"] is True

    # Anchoring on second valley (idx=5, tc=50, sse=1.02 <= 1.05) extracts the second contiguous basin.
    iv_anchor = mod.extract_contiguous_interval(tcs, prof, c=0.05, anchor_idx=5)
    assert iv_anchor["tc_lo"] > 40.0 and iv_anchor["tc_hi"] < 60.0
    assert iv_anchor["multi_modal"] is True

    # Anchoring on the ridge (idx=3, sse=2.0 > 1.05) falls back to global minimum.
    iv_fallback = mod.extract_contiguous_interval(tcs, prof, c=0.05, anchor_idx=3)
    assert iv_fallback["tc_lo"] == pytest.approx(iv_global["tc_lo"])
    assert iv_fallback["tc_hi"] == pytest.approx(iv_global["tc_hi"])


def test_extract_contiguous_interval_edge_cases():
    with pytest.raises(ValueError):
        mod.extract_contiguous_interval(np.array([]), np.array([]), c=0.05)
    with pytest.raises(ValueError):
        mod.extract_contiguous_interval(np.array([1.0, 2.0]), np.array([1.0, 2.0]), c=-0.01)
    iv_inf = mod.extract_contiguous_interval(np.array([1.0, 2.0]), np.array([np.inf, np.inf]), c=0.05)
    assert math.isnan(iv_inf["width"])


# ---------------------------------------------------------------------------
# 3. F2 Profile SSE(t_c) Computation (Synthetic Recovery & State Safety)
# ---------------------------------------------------------------------------

def test_compute_tc_profile_recovers_noiseless_bubble_and_restores_global_flag():
    n = 120
    t = np.arange(n, dtype=float)
    dt = float(n - 1)
    tc_true, m_true, w_true = dt + 15.0, 0.5, 9.0
    X = core.design(t, tc_true, m_true, w_true, allow_inside=False)
    B = -0.6 / (tc_true**m_true - (tc_true - dt) ** m_true)
    C = 0.7 * m_true * abs(B) / w_true
    y = X @ np.array([8.0, B, C, 0.0])

    core.ALLOW_INSIDE = False
    unpol = mod.compute_tc_profile(
        y,
        tc_bounds=(dt + 1.0, dt + 60.0),
        n_tc=21,
        n_m=10,
        n_w=12,
        polish=False,
        extra_tcs=(tc_true,),
        allow_inside=True,
    )
    assert core.ALLOW_INSIDE is False  # global state strictly restored

    pol = mod.compute_tc_profile(
        y,
        tc_bounds=(dt + 1.0, dt + 60.0),
        n_tc=21,
        n_m=10,
        n_w=12,
        polish=True,
        max_nfev=30,
        extra_tcs=(tc_true,),
        allow_inside=False,
    )
    assert core.ALLOW_INSIDE is False
    assert tc_true in pol["tcs"]
    assert abs(pol["tc_min"] - tc_true) < 1e-6
    assert pol["sse_min"] < 1e-12
    assert np.all(pol["prof_sse"] <= unpol["prof_sse"] + 1e-10)


def test_compute_tc_profile_wider_on_pure_powerlaw_than_strong_bubble():
    rng = np.random.default_rng(42)
    n = 150
    t = np.arange(n, dtype=float)
    dt = float(n - 1)
    tc_true, m_true, w_true = dt + 20.0, 0.5, 9.5
    noise = rng.normal(0.0, 0.008, n)
    B = -0.7 / (tc_true**m_true - (tc_true - dt) ** m_true)
    C = 0.85 * m_true * abs(B) / w_true

    X = core.design(t, tc_true, m_true, w_true, allow_inside=False)
    y_bubble = X @ np.array([8.0, B, C, 0.0]) + noise
    y_power = X @ np.array([8.0, B, 0.0, 0.0]) + noise

    tc_bounds = (dt + 1.0, dt + 0.6 * dt)
    p_bub = mod.compute_tc_profile(y_bubble, tc_bounds=tc_bounds, n_tc=25, n_m=10, n_w=12, polish=True, allow_inside=False)
    p_pow = mod.compute_tc_profile(y_power, tc_bounds=tc_bounds, n_tc=25, n_m=10, n_w=12, polish=True, allow_inside=False)

    w_bub = mod.extract_contiguous_interval(p_bub["tcs"], p_bub["prof_sse"], c=0.05)["width"]
    w_pow = mod.extract_contiguous_interval(p_pow["tcs"], p_pow["prof_sse"], c=0.05)["width"]
    assert w_pow > w_bub * 2.0
    assert w_pow / dt >= 0.45


# ---------------------------------------------------------------------------
# 4. Optimizer Comparison, Scale Parity, and Gate Helpers
# ---------------------------------------------------------------------------

def test_fit_window_optimizers_smoke_g3_dominates_tcgrid():
    rng = np.random.default_rng(7)
    n = 80
    t = np.arange(n, dtype=float)
    dt = float(n - 1)
    X = core.design(t, dt + 10.0, 0.5, 8.0, allow_inside=False)
    y = X @ np.array([8.0, -0.05, 0.002, 0.001]) + rng.normal(0.0, 0.01, n)

    core.ALLOW_INSIDE = False
    res = mod.fit_window_optimizers(y, seed=0, n_random=2, include_cold=True)
    assert core.ALLOW_INSIDE is False
    assert set(res.keys()) == {"tcgrid_lm", "g3", "de_trf", "de_trf_cold"}
    lo, hi = mod.v2_bounds(n)
    for opt_name, row in res.items():
        assert math.isfinite(row["sse"]) and row["sse"] >= 0.0
        assert lo[0] - 1e-6 <= row["tc"] <= hi[0] + 1e-6
        assert lo[1] - 1e-6 <= row["m"] <= hi[1] + 1e-6
        assert lo[2] - 1e-6 <= row["w"] <= hi[2] + 1e-6
        assert row["optimizer"] == opt_name
    assert res["g3"]["sse"] <= res["tcgrid_lm"]["sse"] + 1e-12


def _synthetic_opt_frame(de_shift: float = 0.0, flip_box: bool = False) -> pd.DataFrame:
    rows = []
    for d_idx, date in enumerate(("2015-05-15", "2015-06-05", "2022-06-15", "2023-06-15")):
        is_bub = d_idx < 2
        for n in (130, 180, 300, 420):
            scale = mod.scale_for_window(n)
            base_box = is_bub
            base_std = is_bub
            for opt in ("g3", "cand"):
                sse = 1.0 if opt == "g3" else 1.0 + de_shift
                tc = float(n - 1 + (20.0 if is_bub else -15.0))
                box_flag = (not base_box) if (opt == "cand" and flip_box and d_idx == 1) else base_box
                rows.append(
                    {
                        "optimizer": opt,
                        "symbol": "sh000001",
                        "date": date,
                        "regime": "bubble_2015" if is_bub else "normal_2019_2024",
                        "is_bubble_regime": is_bub,
                        "hit_top_120": is_bub,
                        "dd_120": 0.35 if is_bub else 0.08,
                        "n": n,
                        "scale": scale,
                        "tc": tc + (5.0 if opt == "cand" and de_shift > 0 else 0.0),
                        "ahead": tc - (n - 1),
                        "m": 0.5 if is_bub else 0.2,
                        "w": 9.0,
                        "sse": sse,
                        "box": box_flag,
                        "g_fco_standard": base_std,
                        "seconds": 0.1,
                    }
                )
    return pd.DataFrame(rows)


def test_compare_optimizer_pair_and_parity_gate_pass_and_fail():
    df_pass = _synthetic_opt_frame(de_shift=0.0, flip_box=False)
    ps_pass = mod.compare_optimizer_pair(df_pass, "cand", "g3")
    assert ps_pass["frac_gap_gt_1e6"] == 0.0
    assert ps_pass["box_window_jaccard"] == pytest.approx(1.0)
    conf_pass = mod.compute_scale_confidence(df_pass)
    sc_pass = mod.compare_scale_confidence(conf_pass, "cand", "g3")
    gate_pass = mod.evaluate_parity_gate(ps_pass, sc_pass)
    assert gate_pass["pass"] is True
    assert gate_pass["min_pearson_r"] == pytest.approx(1.0)
    assert gate_pass["max_conf_mae"] == pytest.approx(0.0)
    assert gate_pass["min_jaccard_q05"] == pytest.approx(1.0)

    # Introduce >1e-3 SSE degradation and alarm flip -> parity gate must FAIL.
    df_fail = _synthetic_opt_frame(de_shift=0.05, flip_box=True)
    ps_fail = mod.compare_optimizer_pair(df_fail, "cand", "g3")
    assert ps_fail["frac_a_worse_1e3"] == pytest.approx(1.0)
    assert ps_fail["dtc_median"] == pytest.approx(5.0)
    conf_fail = mod.compute_scale_confidence(df_fail)
    sc_fail = mod.compare_scale_confidence(conf_fail, "cand", "g3")
    gate_fail = mod.evaluate_parity_gate(ps_fail, sc_fail)
    assert gate_fail["pass"] is False
    assert gate_fail["checks"]["sse_worse_1e3_ok"] is False
    assert gate_fail["checks"]["jaccard_q05_ok"] is False

    strat = mod.stratified_sse_gap(df_fail, "cand", "g3", ref_opt="g3")
    assert sum(r["n"] for r in strat) == 16


# ---------------------------------------------------------------------------
# 5. F2 Calibration & Real Summarizer Logic
# ---------------------------------------------------------------------------

def test_select_calibrated_c_and_summarize_f2_real():
    synth_summary = [
        {"scenario": "lppls_ar1_s002", "c": 0.01, "coverage": 0.55},
        {"scenario": "lppls_ar1_s002", "c": 0.02, "coverage": 0.82},
        {"scenario": "lppls_ar1_s002", "c": 0.05, "coverage": 0.94},
        {"scenario": "lppls_ar1_s002", "c": 0.10, "coverage": 0.98},
    ]
    assert mod.select_calibrated_c(synth_summary) == pytest.approx(0.02)

    # Build minimal real g3 windows + F2 profile widths:
    # Bubble date has narrow profile (25d), normal date has wide profile (95d).
    g3_df = pd.DataFrame(
        [
            dict(symbol="sh000001", date="2015-05-15", n=200, scale="6-12m", box=True, is_bubble_regime=True, hit_top_120=True, dd_120=0.40),
            dict(symbol="sh000001", date="2023-06-15", n=200, scale="6-12m", box=True, is_bubble_regime=False, hit_top_120=False, dd_120=0.08),
            dict(symbol="sh000001", date="2015-05-15", n=360, scale="12-24m", box=False, is_bubble_regime=True, hit_top_120=True, dd_120=0.40),
            dict(symbol="sh000001", date="2023-06-15", n=360, scale="12-24m", box=False, is_bubble_regime=False, hit_top_120=False, dd_120=0.08),
        ]
    )
    f2_df = pd.DataFrame(
        [
            dict(symbol="sh000001", date="2015-05-15", n=200, ext_c05_width=25.0, ext_c05_wfrac=25.0 / 199.0),
            dict(symbol="sh000001", date="2023-06-15", n=200, ext_c05_width=95.0, ext_c05_wfrac=95.0 / 199.0),
        ]
    )
    ev = mod.summarize_f2_real(g3_df, f2_df, c_star=0.05, mode="ext", width_thresholds=(60.0,), alarm_q=0.05)
    rows_6_12 = {r["variant"]: r for r in ev["filter_eval"] if r["scale"] == "6-12m"}
    assert rows_6_12["baseline_box"]["bubble_recall"] == pytest.approx(1.0)
    assert rows_6_12["baseline_box"]["calm_fp_rate"] == pytest.approx(1.0)
    assert rows_6_12["f2_lt_60d"]["bubble_recall"] == pytest.approx(1.0)
    assert rows_6_12["f2_lt_60d"]["calm_fp_rate"] == pytest.approx(0.0)
    assert rows_6_12["f2_lt_60d"]["a1_top120_all"] == pytest.approx(1.0)


def test_summarize_normal_alarm_pool_computes_exact_tp_fp_survival():
    pool_df = pd.DataFrame(
        [
            # TP date (kept under <60d at c02 & c05, dropped at c10)
            dict(symbol="sh000001", date="2021-01-15", n=190, scale="6-12m", hit_top_120=True, dd_120=0.22,
                 w_c02=20.0, wf_c02=20.0 / 189.0, w_c05=45.0, wf_c05=45.0 / 189.0, w_c10=75.0, wf_c10=75.0 / 189.0),
            # Calm FP date (kept under <60d at c02, dropped at c05 & c10)
            dict(symbol="sh000001", date="2020-10-16", n=190, scale="6-12m", hit_top_120=False, dd_120=0.06,
                 w_c02=30.0, wf_c02=30.0 / 189.0, w_c05=65.0, wf_c05=65.0 / 189.0, w_c10=95.0, wf_c10=95.0 / 189.0),
        ]
    )
    out = mod.summarize_normal_alarm_pool(pool_df)
    by_c = {row["c"]: row for row in out["date_summary"]}
    assert by_c[0.02]["tp_survival"] == pytest.approx(1.0)
    assert by_c[0.02]["fp_survival"] == pytest.approx(1.0)
    assert by_c[0.02]["a1_base"] == pytest.approx(0.5)
    assert by_c[0.02]["a1_f2"] == pytest.approx(0.5)
    assert by_c[0.05]["tp_survival"] == pytest.approx(1.0)
    assert by_c[0.05]["fp_survival"] == pytest.approx(0.0)
    assert by_c[0.05]["a1_f2"] == pytest.approx(1.0)
    assert by_c[0.10]["n_kept"] == 0
    assert math.isnan(by_c[0.10]["a1_f2"])

