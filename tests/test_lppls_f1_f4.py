"""Offline, deterministic unit tests for F1 dense truth map & F4 Lagrange t1* regularization.

Strictly DEV-only (<= 2018-12-31), zero network calls, zero ``exchange_calendars`` dependency.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from research.lppls import core
from research.optim.optimizers import grid_profile
from scripts.audit_stock_math import exp_f1_dense_truth as f1
from scripts.audit_stock_math import exp_f4_lagrange_t1 as f4

# ---------------------------------------------------------------------------
# 1. Strict DEV-Only Anti-Leakage & Stratified 2,000-Window Sample
# ---------------------------------------------------------------------------

def test_dev_loader_strictly_truncates_at_2018_12_31():
    for sym in f1.DEV_INDEXES:
        logp = f1.load_dev_logp(sym)
        assert len(logp) > 504
        assert logp.index.max() <= f1.DEV_END
        assert np.all(np.isfinite(logp.to_numpy(float)))


def test_build_f1_sample_exact_2000_windows_stratified_and_deterministic():
    s1, _ = f1.build_f1_sample()
    s2, _ = f1.build_f1_sample()
    assert s1 == s2
    assert len(s1) == 2000

    df = pd.DataFrame(s1)
    assert set(df["symbol"].unique()) == set(f1.DEV_INDEXES)
    assert (pd.to_datetime(df["date"]) >= f1.DEV_START).all()
    assert (pd.to_datetime(df["date"]) <= f1.DEV_END).all()
    assert (df["scale"] == "6-12m").sum() == 1000
    assert (df["scale"] == "12-24m").sum() == 1000
    assert df["is_bubble_year"].sum() > 200
    assert (~df["is_bubble_year"]).sum() > 1000


# ---------------------------------------------------------------------------
# 2. F1 Dense 3D Reference Solver & Stratification
# ---------------------------------------------------------------------------

def test_gram_grid_sse_matches_svd_grid_profile_for_inside_and_future():
    rng = np.random.default_rng(123)
    n = 120
    t = np.arange(n, dtype=float)
    y = 8.0 + np.cumsum(rng.normal(0.001, 0.015, n))
    dt = float(n - 1)
    tcs = np.linspace(dt - 0.15 * dt, dt + 0.15 * dt, 7)
    ms = np.array([0.01, 0.15, 0.5, 1.2, 2.0])
    ws = np.array([1.5, 7.0, 15.0, 45.0])

    prev = core.ALLOW_INSIDE
    try:
        for allow_in in (True, False):
            core.ALLOW_INSIDE = allow_in
            svd_g = grid_profile(t, y, tcs, ms, ws)
            gram_g = f1.gram_grid_sse(t, y, tcs, ms, ws, allow_inside=allow_in)
            both_fin = np.isfinite(svd_g) & np.isfinite(gram_g)
            assert np.any(both_fin)
            assert np.max(np.abs(svd_g[both_fin] - gram_g[both_fin])) < 1e-8
            if not allow_in:
                # Inside tcs must be inf in both implementations
                assert np.all(np.isinf(gram_g[tcs <= dt]))
    finally:
        core.ALLOW_INSIDE = prev


def test_dense_truth_solve_recovers_noiseless_lppls_and_restores_flag():
    n = 100
    t = np.arange(n, dtype=float)
    dt = float(n - 1)
    tc0, m0, w0 = dt + 10.0, 0.45, 8.5
    X = core.design(t, tc0, m0, w0, allow_inside=False)
    B = -0.5 / (tc0**m0 - (tc0 - dt) ** m0)
    C = 0.6 * m0 * abs(B) / w0
    y = X @ np.array([8.0, B, C, 0.0])
    lo, hi = f1.v2_bounds(n)

    core.ALLOW_INSIDE = False
    res = f1.dense_truth_solve(
        t, y, lo, hi, n_tc=30, n_m_low=6, n_m_high=8, n_w=24, n_top_global=4, allow_inside=True
    )
    assert core.ALLOW_INSIDE is False
    assert res["sse"] < 1e-12
    assert abs(res["theta"][0] - tc0) < 1e-3
    assert abs(res["theta"][1] - m0) < 1e-3
    assert abs(res["theta"][2] - w0) < 1e-2


def test_benchmark_single_window_and_f1_summary_6_strata():
    rng = np.random.default_rng(7)
    n = 80
    t = np.arange(n, dtype=float)
    dt = float(n - 1)
    X = core.design(t, dt + 8.0, 0.5, 9.0, allow_inside=False)
    y = X @ np.array([8.0, -0.05, 0.002, 0.001]) + rng.normal(0.0, 0.01, n)

    row = f1.benchmark_single_window(
        y,
        seed=0,
        n_random=2,
        dense_kwargs=dict(n_tc=20, n_m_low=5, n_m_high=6, n_w=16, n_top_global=3),
    )
    assert row["g3_sse"] <= min(row["tcgrid_lm_sse"], row["de_lbfgsb_sse"]) + 1e-12
    for m in ("tcgrid_lm", "de_lbfgsb", "g3", "de_trf"):
        assert row[f"{m}_rel_gap"] >= -1e-12
        assert row[f"{m}_sse"] >= row["truth_sse"] - 1e-12

    # Construct 6-row synthetic DataFrame hitting all 2x3 strata cleanly.
    mock_rows = []
    for ahead in (-20.0, 15.0):
        for m_val in (0.15, 0.55, 1.35):
            r = dict(row)
            r["truth_ahead"] = ahead
            r["truth_m"] = m_val
            r["scale"] = "6-12m" if ahead < 0 else "12-24m"
            r["is_bubble_year"] = ahead >= 0
            mock_rows.append(r)
    summ = f1.summarize_f1_results(pd.DataFrame(mock_rows))
    strata_keys = {(x["tc_zone"], x["m_zone"]) for x in summ["stratified_2x3"] if x["method"] == "g3"}
    assert strata_keys == {
        ("inside(ahead<0)", "m<0.3"),
        ("inside(ahead<0)", "0.3<=m<=0.9"),
        ("inside(ahead<0)", "m>0.9"),
        ("future(ahead>=0)", "m<0.3"),
        ("future(ahead>=0)", "0.3<=m<=0.9"),
        ("future(ahead>=0)", "m>0.9"),
    }


# ---------------------------------------------------------------------------
# 3. F4 Scale-Stratified Demos-Sornette Lagrange Selection
# ---------------------------------------------------------------------------

def test_lagrange_scale_select_recovers_exact_hockey_stick_elbow():
    # Pure bubble for N <= 180 (flat chi2_np = 0.01); pre-bubble misfit raises chi2_np for N > 180.
    ns = np.array(f4.F4_WIN_6_12M, dtype=float)
    elbow = 184.0  # exact grid point in F4_WIN_6_12M (130, 139, ..., 184, ..., 247)
    chi_np = np.where(ns <= elbow, 0.01, 0.01 + 0.002 * (ns - elbow))
    sse = chi_np * (ns - f4.LPPLS_P)
    df = pd.DataFrame({"n": ns, "sse": sse, "box": ns <= elbow})

    res = f4.lagrange_scale_select(df, p=f4.LPPLS_P, top_frac=0.15, clamp_lambda=True)
    assert res["lam_raw"] > 0.0
    assert res["n_star"] == pytest.approx(elbow)
    assert res["k_top15"] == 3  # ceil(0.15 * 14) = 3
    assert abs(res["n_top15_med"] - elbow) <= 9.0
    assert res["single_box"] is True


def test_lagrange_scale_select_clamps_negative_slope_and_isolates_scales():
    # Negative slope (longer windows have lower chi2_np): clamp_lambda=True avoids punishing large N.
    ns = np.array([130.0, 150.0, 170.0, 190.0, 210.0])
    chi_np = np.array([0.05, 0.04, 0.03, 0.02, 0.01])
    df_neg = pd.DataFrame({"n": ns, "sse": chi_np * (ns - 7.0), "box": [False, False, False, False, True]})

    clamped = f4.lagrange_scale_select(df_neg, clamp_lambda=True)
    assert clamped["lam_raw"] < 0.0
    assert clamped["lam_used"] == pytest.approx(0.0)
    assert clamped["n_star"] == pytest.approx(210.0)

    # Cross-scale distortion test: 6-12m has elbow at 184, while 12-24m has huge regime-break SSE.
    rows = []
    for n in f4.F4_WIN_6_12M:
        c = 0.01 if n <= 184 else 0.01 + 0.0005 * (n - 184)
        rows.append({"n": n, "scale": "6-12m", "sse": c * (n - 7), "box": n == 184})
    for n in f4.F4_WIN_12_24M:
        c = 0.05 + 0.005 * (n - 260)
        rows.append({"n": n, "scale": "12-24m", "sse": c * (n - 7), "box": False})
    sel = f4.evaluate_asof_selectors(pd.DataFrame(rows))
    assert sel["6-12m"]["n_star"] == pytest.approx(184.0)
    assert sel["6-12m"]["single_box"] is True
    # Legacy cross-scale polyfit gets distorted by the steep 12-24m slope and does not pick 184.
    assert sel["legacy"]["n_star"] != pytest.approx(184.0)


def test_synthetic_two_regime_bubble_and_all_6_null_generators():
    b = f4.sample_two_regime_bubble(seed=1001, total_len=520, sigma=0.01)
    assert len(b["y"]) == 520
    assert 155 <= b["n_true"] <= 225
    assert b["t1_true"] == 520 - b["n_true"]
    assert np.all(np.isfinite(b["y"]))
    # Continuity at t1_true: step size should be on the order of daily sigma, no artificial jump.
    jump = abs(float(b["y"][b["t1_true"]] - b["y"][b["t1_true"] - 1]))
    assert jump < 0.15

    for kind in f4.NULL_TYPES:
        y = f4.sample_f4_null(kind, seed=42, n=520)
        assert y.shape == (520,)
        assert np.all(np.isfinite(y))
        assert np.std(y) > 0.0
    with pytest.raises(ValueError):
        f4.sample_f4_null("not_a_null", seed=0)


def test_alarm_metrics_and_circular_shift_null_determinism():
    gpos = np.arange(0, 1000, 20)
    tpos = np.array([250, 650])
    alarm = np.zeros(len(gpos), dtype=bool)
    alarm[10] = True  # pos 200 -> hits top 250 within H=120
    alarm[20] = True  # pos 400 -> miss (next top 650 is 250 away)
    a1, a2 = f4.alarm_metrics(alarm, tpos, gpos, horizon=120)
    assert a1 == pytest.approx(0.5)
    assert a2 == pytest.approx(0.5)

    nu1 = f4.circular_shift_null(alarm, tpos, gpos, horizon=120, n_perm=50, seed=99)
    nu2 = f4.circular_shift_null(alarm, tpos, gpos, horizon=120, n_perm=50, seed=99)
    assert np.array_equal(nu1, nu2)
    assert np.all((nu1 >= 0.0) & (nu1 <= 1.0))


def test_compute_dev_top_dates_strictly_within_dev():
    logp = f1.load_dev_logp("sh000001")
    tops = f4.compute_dev_top_dates(logp)
    assert len(tops) > 5
    assert tops.max() <= f1.DEV_END
