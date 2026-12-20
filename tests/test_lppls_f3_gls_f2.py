"""Deterministic unit tests for F3 (Prais-Winsten AR(1)-GLS + LRS diagnostics)
and Whitened F2 (t_c profile identifiability).

Zero network calls, zero exchange_calendars dependency, strictly deterministic.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.lppls import core  # noqa: E402
from research.lppls.gls import (  # noqa: E402
    RHO_CLIP,
    concentrated_nll,
    dickey_fuller_t,
    effective_sse,
    estimate_ar1_rho,
    extract_contiguous_interval,
    fit_gls,
    fit_gls_pair,
    fit_ols,
    gls_lin_fit,
    gls_lin_fit_mle,
    gls_tc_profile_interval,
    grid_profile_pw,
    mean_reversion_half_life,
    prais_winsten_transform,
    residual_diagnostics,
    v2_search_bounds,
)
from scripts.audit_stock_math.exp_f3_gls_f2 import (  # noqa: E402
    BUBBLE_SCENARIOS,
    DEV_END,
    INDEXES,
    NULL_SCENARIOS,
    _render_report,
    alarm_a1_a2,
    circular_shift_null,
    dev_top_dates,
    load_dev_index,
    make_synthetic_bubble,
    make_synthetic_null,
)


def _pw_matrix(n: int, rho: float) -> np.ndarray:
    P = np.zeros((n, n), dtype=np.float64)
    P[0, 0] = math.sqrt(1.0 - rho * rho)
    for i in range(1, n):
        P[i, i] = 1.0
        P[i, i - 1] = -rho
    return P


class TestPraisWinstenAlgebra:
    @pytest.mark.parametrize("rho", [0.0, 0.5, -0.4, 0.85, 0.95])
    def test_exact_ar1_precision_factorization(self, rho: float) -> None:
        """Verify P(rho)^T P(rho) == (1 - rho^2) * Omega(rho)^{-1} to machine precision."""
        n = 25
        idx = np.arange(n)
        omega = rho ** np.abs(idx[:, None] - idx[None, :])
        omega_inv = np.linalg.inv(omega)
        P = _pw_matrix(n, rho)
        np.testing.assert_allclose(P.T @ P, (1.0 - rho * rho) * omega_inv, atol=1e-11, rtol=1e-11)

        rng = np.random.default_rng(123)
        X = rng.standard_normal((n, 4))
        y = rng.standard_normal(n)
        wX, wy = prais_winsten_transform(X, y, rho)
        np.testing.assert_allclose(wX, P @ X, atol=1e-12)
        np.testing.assert_allclose(wy, P @ y, atol=1e-12)

    def test_batched_prais_winsten_matches_2d(self) -> None:
        rng = np.random.default_rng(7)
        X = rng.standard_normal((3, 5, 20, 4))
        y = rng.standard_normal((3, 5, 20))
        wX, wy = prais_winsten_transform(X, y, 0.72)
        wX_ref, wy_ref = prais_winsten_transform(X[2, 4], y[2, 4], 0.72)
        np.testing.assert_allclose(wX[2, 4], wX_ref, atol=1e-12)
        np.testing.assert_allclose(wy[2, 4], wy_ref, atol=1e-12)

    def test_concentrated_nll_jacobian_and_monotonicity(self) -> None:
        n = 200
        sse = 0.04
        # At rho=0, reduces strictly to (n/2) * ln(sse/n)
        assert math.isclose(concentrated_nll(sse, 0.0, n), 0.5 * n * math.log(sse / n), rel_tol=1e-12)
        # Jacobian term penalizes rho -> 1 at fixed SSE
        nll_0 = concentrated_nll(sse, 0.0, n)
        nll_99 = concentrated_nll(sse, RHO_CLIP, n)
        assert nll_99 > nll_0 + 1.5
        # effective_sse is strictly monotone with concentrated_nll
        assert effective_sse(sse, RHO_CLIP, n) > effective_sse(sse, 0.0, n)
        assert math.isclose(
            0.5 * n * math.log(effective_sse(sse, 0.8, n) / n),
            concentrated_nll(sse, 0.8, n),
            rel_tol=1e-12,
        )


class TestGLSFittingAndDiagnostics:
    def test_grid_profile_pw_matches_gls_lin_fit(self) -> None:
        t, y, truth = make_synthetic_bubble("bubble_ar1_085", n=120, sigma=0.02, seed=11)
        tcs_ext = np.array([105.0, 119.0, 130.0])
        tcs_fut = np.array([121.0, 132.0, 145.0])
        ms = np.array([0.3, 0.65])
        ws = np.array([7.0, 10.5])

        for allow_in, tcs in ((True, tcs_ext), (False, tcs_fut)):
            for rho in (0.0, 0.78):
                grid = grid_profile_pw(t, y, tcs, ms, ws, rho=rho, allow_inside=allow_in)
                for i, tc in enumerate(tcs):
                    for j, m in enumerate(ms):
                        for l_, w in enumerate(ws):
                            _, sse_ref, _, _ = gls_lin_fit(t, y, tc, m, w, rho=rho, allow_inside=allow_in)
                            np.testing.assert_allclose(grid[i, j, l_], sse_ref, rtol=1e-9, atol=1e-12)

    def test_gls_recovers_ar1_rho_and_whitens_without_mutating_core(self) -> None:
        orig_allow = core.ALLOW_INSIDE
        t, y, truth = make_synthetic_bubble("bubble_ar1_085", n=250, sigma=0.025, seed=42)

        nll_it, sse_it, rho_it, beta_it = gls_lin_fit(
            t, y, truth["tc"], truth["m"], truth["w"], rho=None, n_iter=3, allow_inside=False
        )
        nll_ml, sse_ml, rho_ml, beta_ml = gls_lin_fit_mle(
            t, y, truth["tc"], truth["m"], truth["w"], allow_inside=False
        )
        assert beta_it is not None and beta_ml is not None
        assert 0.70 <= rho_it <= 0.96
        assert 0.70 <= rho_ml <= 0.96
        assert abs(nll_it - nll_ml) < 0.5
        assert abs(rho_it - rho_ml) < 0.05

        diag = residual_diagnostics(
            t, y, truth["tc"], truth["m"], truth["w"], beta_it, rho_pw=rho_it, allow_inside=False
        )
        assert diag["rho_raw"] > 0.70
        assert abs(diag["rho_u"]) < 0.20
        assert 1.6 <= diag["dw_u"] <= 2.4
        assert core.ALLOW_INSIDE == orig_allow

    def test_jacobian_prevents_rho_collapse_on_iid_bubble(self) -> None:
        t, y, truth = make_synthetic_bubble("bubble_iid", n=250, sigma=0.025, seed=19)
        _, _, rho_ml, _ = gls_lin_fit_mle(
            t, y, truth["tc"], truth["m"], truth["w"], allow_inside=True
        )
        assert abs(rho_ml) < 0.25

    def test_fit_gls_pair_matches_individual_calls_exactly(self) -> None:
        t, y, _ = make_synthetic_bubble("bubble_ar1_060", n=160, sigma=0.02, seed=5)
        lo, hi = v2_search_bounds(len(y))
        r_ols = fit_ols(t, y, lo, hi, n_tc=14, n_m=6, n_w=8, topk=3, n_random=2, seed=5)
        p_2s, p_cf = fit_gls_pair(t, y, lo, hi, n_tc=14, n_m=6, n_w=8, topk=3, n_random=2, ols_init=r_ols, seed=5)
        s_2s = fit_gls(t, y, lo, hi, mode="fgls_2step", n_tc=14, n_m=6, n_w=8, topk=3, n_random=2, ols_init=r_ols, seed=5)
        s_cf = fit_gls(t, y, lo, hi, mode="conc_fgls", n_tc=14, n_m=6, n_w=8, topk=3, n_random=2, ols_init=r_ols, seed=5)

        np.testing.assert_allclose(p_2s.theta, s_2s.theta, atol=1e-12)
        np.testing.assert_allclose(p_2s.beta, s_2s.beta, atol=1e-12)
        assert math.isclose(p_2s.nll, s_2s.nll, rel_tol=1e-12)
        np.testing.assert_allclose(p_cf.theta, s_cf.theta, atol=1e-12)
        np.testing.assert_allclose(p_cf.beta, s_cf.beta, atol=1e-12)
        assert math.isclose(p_cf.nll, s_cf.nll, rel_tol=1e-12)

    def test_lrs_stationarity_diagnostics(self) -> None:
        assert math.isclose(mean_reversion_half_life(0.5), 1.0, rel_tol=1e-12)
        assert mean_reversion_half_life(0.0) == 0.0
        assert math.isinf(mean_reversion_half_life(1.0))

        rng = np.random.default_rng(101)
        white = rng.standard_normal(300)
        rw = np.cumsum(white)
        assert dickey_fuller_t(white, with_const=True) < -8.0
        assert dickey_fuller_t(rw, with_const=True) > -3.0
        assert abs(estimate_ar1_rho(white)) < 0.2
        assert estimate_ar1_rho(rw) > 0.90


class TestWhitenedF2Profile:
    def test_extract_contiguous_interval_interpolation_and_multimodal(self) -> None:
        grid = np.array([0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0])
        # Two separate basins below threshold=2.0: around 2.0 and around 6.0
        delta = np.array([4.0, 3.0, 0.0, 1.0, 5.0, 3.0, 0.5, 4.0])
        lo, hi, hl, hr, nseg = extract_contiguous_interval(grid, delta, 2.0, anchor_tc=2.0)
        assert nseg == 2
        assert not hl and not hr
        # Left crossing between (1, 3.0) and (2, 0.0) at 2.0 => 1 + (3-2)/3 = 1.3333...
        # Right crossing between (3, 1.0) and (4, 5.0) at 2.0 => 3 + (2-1)/4 = 3.25
        np.testing.assert_allclose(lo, 1.0 + 1.0 / 3.0, atol=1e-12)
        np.testing.assert_allclose(hi, 3.25, atol=1e-12)

        # Anchor in second basin selects only second basin
        lo2, hi2, _, _, nseg2 = extract_contiguous_interval(grid, delta, 2.0, anchor_tc=6.0)
        assert nseg2 == 2
        assert 5.0 < lo2 < 6.0 < hi2 < 7.0

    def test_profile_shift_invariance_and_whitening_widens_gbm_fut(self) -> None:
        t, y = make_synthetic_null("null_gbm0", n=180, sigma=0.02, seed=42)
        p1 = gls_tc_profile_interval(
            t, y, 1.92, grid_mode="fut", obj_mode="gls_conc", n_tc=19, n_m=6, n_w=8, polish_mw=False
        )
        p2 = gls_tc_profile_interval(
            t, y + 7.5, 1.92, grid_mode="fut", obj_mode="gls_conc", n_tc=19, n_m=6, n_w=8, polish_mw=False
        )
        np.testing.assert_allclose(p1.profile_delta, p2.profile_delta, atol=1e-6)
        assert math.isclose(p1.width, p2.width, abs_tol=1e-6)

        # Under strictly future grid and Wilks threshold 1.92, PW-GLS should be much wider than OLS on GBM
        p_ols = gls_tc_profile_interval(
            t, y, 1.92, grid_mode="fut", obj_mode="ols", n_tc=19, n_m=6, n_w=8, polish_mw=False
        )
        assert p1.width > p_ols.width


class TestDevHygieneAndMetrics:
    def test_dev_loader_and_top_labels_strictly_le_2018(self) -> None:
        for sym in INDEXES:
            dates, logp = load_dev_index(sym)
            assert len(dates) == len(logp) and len(dates) > 500
            assert dates.is_monotonic_increasing
            assert dates.max() <= DEV_END
            assert np.all(np.isfinite(logp))
            tops = dev_top_dates(dates, logp)
            assert len(tops) > 0
            assert tops.max() <= DEV_END

    def test_alarm_a1_a2_and_circular_shift_determinism(self) -> None:
        gpos = np.arange(0, 2000, 10)
        tpos = np.array([500, 1000, 1500])
        alarm = np.zeros(len(gpos), dtype=bool)
        # Fire alarms 30 bars before each top
        for tp in tpos:
            alarm[gpos == tp - 30] = True
        a1, a2 = alarm_a1_a2(alarm, tpos, gpos, H=120)
        assert a1 == 1.0 and a2 == 1.0

        zero_a1, zero_a2 = alarm_a1_a2(np.zeros_like(alarm), tpos, gpos, H=120)
        assert math.isnan(zero_a1) and math.isnan(zero_a2)

        nu1 = circular_shift_null(alarm, tpos, gpos, H=120, rng=np.random.default_rng(77))
        nu2 = circular_shift_null(alarm, tpos, gpos, H=120, rng=np.random.default_rng(77))
        np.testing.assert_array_equal(nu1, nu2)
        assert np.nanmean(nu1[:, 0]) < 0.5

    def test_render_report_executes_without_formatting_errors(self) -> None:
        """Smoke-test every f-string and table path in _render_report."""
        rec_rows = []
        for sc in BUBBLE_SCENARIOS:
            for m in ("OLS (v2 baseline)", "F3: 2-step PW-FGLS", "F3: Conc PW-FGLS", "F3-diag: Conc PW-FGLS (fut only)"):
                rec_rows.append(
                    {
                        "scenario": sc, "method": m,
                        "med_err_tc": 10.0, "imp_tc": 0.1,
                        "med_err_m": 0.1, "imp_m": 0.25,
                        "med_err_w": 1.0, "imp_w": 0.30,
                        "box_rate": 0.8, "rho_med": 0.7, "rho_u_med": 0.01, "df_t_med": -4.0,
                    }
                )
        f3_rec_df = pd.DataFrame(rec_rows)
        f3_gate_summary = {
            k: {
                "imp_tc": 0.1, "imp_m": 0.25, "imp_w": 0.3,
                "ar1_imp_tc": 0.12, "ar1_imp_m": 0.28, "ar1_imp_w": 0.32,
                "pass_20pct_all3": False, "pass_20pct_ar1_only": False,
            }
            for k in ("fgls2s", "conc", "conc_fut")
        }
        fp_cols = ["ols_box", "ols_box_df", "ols_box_lrs", "fgls2s_box", "conc_box", "conc_box_df", "conc_box_lrs"]
        fp_by_kind = pd.DataFrame(
            [{c: 0.05 for c in fp_cols + ["ols_rho_raw", "ols_df_t", "conc_rho", "conc_rho_u"]} for _ in NULL_SCENARIOS],
            index=list(NULL_SCENARIOS),
        )
        fp_overall = pd.Series({c: 0.05 for c in fp_cols})
        f3_fp_gate = {c: True for c in fp_cols if c != "ols_box"}
        f2_bub_table = pd.DataFrame(
            [
                {
                    "config": "Whitened F2 gls_conc (fut, cal q90)",
                    "threshold_dNLL": 2.1, "cov_ar1_060": 0.9, "cov_ar1_085": 0.9,
                    "cov_garch": 0.9, "cov_pooled": 0.9, "bub_width_med": 0.18,
                }
            ]
        )
        f2_null_rows = []
        for cfg in (
            "OLS F2 (fut, cal q90)",
            "Whitened F2 gls_conc (ext, cal q90)",
            "Whitened F2 gls_conc (fut, cal q90)",
            "Whitened F2 gls_conc (fut_wide, cal q90)",
        ):
            f2_null_rows.append(
                {
                    "config": cfg, "thr": 2.1,
                    **{k: 0.45 for k in NULL_SCENARIOS},
                    "pooled_med": 0.45, "share_ge50_pooled": 0.4, "nulls_passing_ge50": 2, "right_censored_share": 0.5,
                }
            )
        f2_null_table = pd.DataFrame(f2_null_rows)
        f2_verdicts = {
            cfg: {"cov_ok": True, "bub_cov": 0.9, "null_med_width": 0.45, "nulls_ge50": 2, "pass_synthetic_gate": False}
            for cfg in (
                "Whitened F2 gls_conc (ext, cal q90)",
                "Whitened F2 gls_conc (fut, cal q90)",
                "Whitened F2 gls_conc (fut_wide, cal q90)",
            )
        }
        dev_scan_df = pd.DataFrame(
            [
                {
                    "symbol": sym, "date": "2010-01-04", "n": 250, "scale": "6-12m",
                    "ols_box": True, "ols_rho": 0.88, "ols_df_t": -3.1,
                    "fgls2s_box": True, "fgls2s_rho": 0.88, "fgls2s_df_t": -3.1,
                    "conc_box": True, "conc_rho": 0.88, "conc_rho_u": 0.02, "conc_df_t": -3.1,
                    "f2_w_fut": 42.0, "f2_w_ext": 25.0,
                }
                for sym in INDEXES
            ]
        )
        dev_grid_df = pd.DataFrame(
            [
                {
                    "symbol": "sh000001", "arm": "ols_box", "scale": "6-12m", "sample": "ex",
                    "q": 0.2, "H": 120, "n_alarm": 5, "n_top": 3,
                    "A1": 0.2, "A1_null": 0.15, "A1_p": 0.4, "A2": 0.3, "A2_null": 0.2, "A2_p": 0.4,
                }
            ]
        )
        dev_summary_df = pd.DataFrame(
            [
                {
                    "arm": a, "label": a, "full_n_alarm_sum": 10, "full_A1_mean": 0.3, "full_A1_null": 0.2,
                    "full_A2_mean": 0.5, "dA1_vs_ols_med": 0.0, "dA2_vs_ols_med": 0.0,
                    "ex_A1_mean": 0.15, "ex_A1_null": 0.12, "ex_indices_tested": 5, "ex_indices_pass": 0,
                    "dev_gate_pass": False,
                }
                for a in ("ols_box", "conc_box")
            ]
        )
        idx_dates = pd.date_range("2010-01-04", periods=5, freq="B")
        index_data = {sym: (idx_dates, np.zeros(5), pd.DatetimeIndex([idx_dates[-1]])) for sym in INDEXES}
        md = _render_report(
            total_sec=10.0, t_bub=2.0, t_nul=3.0, t_dev=5.0,
            n_bubble_seeds=40, n_null_seeds=30, dev_step=20, workers=6,
            f3_rec_df=f3_rec_df, f3_gate_summary=f3_gate_summary,
            fp_by_kind=fp_by_kind, fp_overall=fp_overall, f3_fp_gate=f3_fp_gate,
            f3_synth_pass=False, f2_bub_table=f2_bub_table, f2_null_table=f2_null_table,
            f2_verdicts=f2_verdicts, f2_synth_pass=False,
            c_gls_fut_cal=2.1, c_gls_ext_cal=2.4, c_ols_fut_cal=9.5, c_ols_ext_cal=11.0,
            dev_scan_df=dev_scan_df, dev_grid_df=dev_grid_df, dev_summary_df=dev_summary_df,
            index_data=index_data,
        )
        assert "## 1. 门检总判" in md
        assert "## 7. 残酷诚实科学复盘与生产/Stage 4 决策建议" in md
        assert "\\Delta\\text{NLL}" in md

