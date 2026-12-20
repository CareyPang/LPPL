"""F4 Corrected Scale-Stratified Demos-Sornette Lagrange Regularization (t1*).

Implements literature-faithful Demos-Sornette (2017/2019) Lagrange window
selection ``chi2_lambda(N) = SSE/(N - p) - lambda * N`` (``p = 7``) estimated
per scale on contiguous valid windows, comparing:
  - ``lag_single`` : per-scale single argmin ``N*`` (``t1* = t2 - N* + 1``)
  - ``lag_top15``  : per-scale top-15% lowest-``chi2_lambda`` window cluster
  - ``lag_legacy`` : legacy cross-scale ``lppls_rules.lagrange_pick``
  - ``fixed_grid`` : standard fixed-grid ensemble confidence baseline

Evaluates:
  1. Synthetic Gate:
     (a) Two-regime bubbles with known true start ``t1_true`` + AR(1) residuals
         (gate: median ``|t1* - t1_true| / N_true < 0.20``),
     (b) 6 null types (GBM0, GBM strong-drift, pure power-law, AR(1), GARCH-GBM,
         Student-t RW; gate: false-positive / confidence distribution <= fixed_grid).
  2. DEV-Segment Evaluation (2000-01-01..2018-12-31, 6 A-share indices,
     strictly DEV-only with zero 2019+ data leakage):
     A1/A2 (H=120) overall and excluding {2007, 2008, 2014, 2015} against
     1,000-permutation circular-shift null (gate: >= 4/6 indices beat null and
     A1/A2 not inferior to fixed_grid).

Usage:
    PYTHONPATH=. python scripts/audit_stock_math/exp_f4_lagrange_t1.py \
        --workers 12 --out-json /path/to/f4_results.json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

# Prevent BLAS oversubscription across multiprocessing workers.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "1")

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy.optimize import least_squares  # noqa: E402

from research.features.lppls_rules import _derived, lagrange_pick, rules  # noqa: E402
from research.labels.top import consensus_tops, epsilon_tops, event_segments, label_top  # noqa: E402
from research.lppls import core  # noqa: E402
from research.optim.optimizers import _resid  # noqa: E402
from research.synth.lppls_synth import make_noise  # noqa: E402
from scripts.audit_stock_math.exp_f1_dense_truth import (  # noqa: E402
    DEV_END,
    DEV_INDEXES,
    DEV_START,
    gram_grid_sse,
    load_dev_logp,
    resolve_frozen_root,
    scale_for_window,
    v2_bounds,
)

# ---------------------------------------------------------------------------
# Protocol Constants (strict DEV-only 2000-2018)
# ---------------------------------------------------------------------------

# 14 contiguous windows per scale -> top-15% = ceil(0.15 * 14) = 3 windows/scale.
# Fixed-grid granularity = 1/14 = 7.14%, cleanly separating q=0.05 (>=1), 0.10 (>=2), 0.20 (>=3).
F4_WIN_6_12M: tuple[int, ...] = tuple(range(130, 248, 9))    # 130,139,...,247 (14 windows)
F4_WIN_12_24M: tuple[int, ...] = tuple(range(260, 495, 18))  # 260,278,...,494 (14 windows)
F4_WINDOWS: tuple[int, ...] = F4_WIN_6_12M + F4_WIN_12_24M   # 28 contiguous windows

LPPLS_P = 7
TOP_CLUSTER_FRAC = 0.15
EX_BUBBLE_YEARS: frozenset[int] = frozenset({2007, 2008, 2014, 2015})
DEV_HORIZON = 120
DEV_THRESHOLDS: tuple[float, ...] = (0.05, 0.10, 0.20)
N_PERM = 1000
MIN_SHIFT_DAYS = 250
DEFAULT_DEV_STEP = 20  # ~monthly across all 6 DEV indices (~958 dates x 28 = ~26,824 fits)

NULL_TYPES: tuple[str, ...] = (
    "gbm0",
    "gbm_drift",
    "power_only",
    "ar1",
    "garch_gbm",
    "student_t_rw",
)


# ---------------------------------------------------------------------------
# Fast Exact v2 Window Fitter (Normalized Gram+eigh 40x15x24 + Top-3 SVD TRF)
# ---------------------------------------------------------------------------

def fast_v2_fit(
    y: np.ndarray,
    *,
    warm_starts: list[tuple[float, float, float]] | None = None,
    n_tc: int = 40,
    n_w: int = 24,
    topk: int = 3,
) -> dict[str, Any]:
    """Fast high-accuracy LPPLS v2 solver matching g3 within ~1e-11 on future/mid-m windows.

    Uses exact column-normalized Gram+eigh batch linear elimination on a
    log-m-enriched 3D grid (40x15x24 = 14,400 points) followed by top-K diverse
    bounded TRF polishes (plus optional warm starts) verified via exact SVD ``core.lin_fit``.
    """
    prev_inside = core.ALLOW_INSIDE
    core.ALLOW_INSIDE = True
    try:
        y_arr = np.asarray(y, dtype=float)
        n = len(y_arr)
        t = np.arange(n, dtype=float)
        lo, hi = v2_bounds(n)

        tcs = np.linspace(lo[0], hi[0], int(n_tc))
        ms = np.unique(np.concatenate([np.geomspace(lo[1], 0.3, 6), np.linspace(0.3, hi[1], 10)]))
        ws = np.linspace(lo[2], hi[2], int(n_w))

        grid = gram_grid_sse(t, y_arr, tcs, ms, ws, allow_inside=True)
        prof = grid.reshape(len(tcs), -1).min(axis=1)
        starts: list[tuple[int, np.ndarray]] = []
        for idx in np.argsort(prof):
            if not np.isfinite(prof[idx]):
                break
            if len(starts) >= int(topk):
                break
            if all(abs(int(idx) - s[0]) >= 2 for s in starts):
                j, l_idx = np.unravel_index(int(np.argmin(grid[idx])), grid[idx].shape)
                starts.append((int(idx), np.array([tcs[idx], ms[j], ws[l_idx]], dtype=float)))

        cand_thetas = [s[1] for s in starts]
        if warm_starts:
            for ws_th in warm_starts:
                arr = np.asarray(ws_th, dtype=float)
                if arr.shape == (3,) and np.all(np.isfinite(arr)):
                    cand_thetas.append(np.clip(arr, lo, hi))

        best_s = np.inf
        best_x = cand_thetas[0]
        for x0 in cand_thetas:
            try:
                r = least_squares(
                    _resid,
                    np.clip(x0, lo, hi),
                    args=(t, y_arr),
                    bounds=(lo, hi),
                    method="trf",
                    x_scale="jac",
                    ftol=1e-10,
                    xtol=1e-10,
                    gtol=1e-9,
                    max_nfev=150,
                )
                s_ex, _ = core.lin_fit(t, y_arr, float(r.x[0]), float(r.x[1]), float(r.x[2]))
                if np.isfinite(s_ex) and s_ex < best_s:
                    best_s, best_x = float(s_ex), r.x.copy()
            except Exception:  # noqa: BLE001
                continue

        sse_val, beta = core.lin_fit(t, y_arr, float(best_x[0]), float(best_x[1]), float(best_x[2]))
        if beta is None or not np.isfinite(sse_val):
            raise RuntimeError(f"Infeasible fast_v2_fit at n={n}")
        A, B, C1, C2 = map(float, beta)
        sst = float(((y_arr - y_arr.mean()) ** 2).sum())
        return {
            "n": int(n),
            "scale": scale_for_window(int(n)),
            "tc": float(best_x[0]),
            "m": float(best_x[1]),
            "w": float(best_x[2]),
            "A": A,
            "B": B,
            "C1": C1,
            "C2": C2,
            "sse": float(sse_val),
            "r2": 1.0 - float(sse_val) / sst if sst > 0 else float("nan"),
            "y_std": float(np.std(y_arr)),
            "pow_tc": float(best_x[0]),
            "pow_m": float(best_x[1]),
            "pow_B": B,
            "pow_sse": float(sse_val),
        }
    finally:
        core.ALLOW_INSIDE = prev_inside


def fit_windows_for_asof(
    y_slice: np.ndarray,
    windows: tuple[int, ...] = F4_WINDOWS,
) -> pd.DataFrame:
    """Fit all contiguous windows ending at y_slice[-1] with adjacent warm-start propagation."""
    end_idx = len(y_slice) - 1
    rows: list[dict[str, Any]] = []
    prev_n: int | None = None
    prev_theta: tuple[float, float, float] | None = None
    for n in sorted(windows):
        if end_idx + 1 < n:
            continue
        seg = np.asarray(y_slice[end_idx + 1 - n : end_idx + 1], dtype=float)
        ws = None
        if prev_theta is not None and prev_n is not None:
            prev_ahead = prev_theta[0] - (prev_n - 1)
            ws = [(float(n - 1 + prev_ahead), prev_theta[1], prev_theta[2])]
        row = fast_v2_fit(seg, warm_starts=ws)
        prev_n = int(n)
        prev_theta = (row["tc"], row["m"], row["w"])
        rows.append(row)
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    df["date"] = pd.Timestamp("2000-01-01")
    d = _derived(df)
    d["box"] = rules(d)["box"].astype(bool)
    return d


# ---------------------------------------------------------------------------
# Demos-Sornette (2017/2019) Scale-Stratified Lagrange Selection
# ---------------------------------------------------------------------------

def lagrange_scale_select(
    scale_df: pd.DataFrame,
    *,
    p: int = LPPLS_P,
    top_frac: float = TOP_CLUSTER_FRAC,
    clamp_lambda: bool = True,
) -> dict[str, Any]:
    """Scale-stratified Demos-Sornette Lagrange regularization on valid contiguous windows.

    Computes ``chi2_np(N) = SSE / (N - p)``, estimates overfitting slope
    ``lam = slope(chi2_np vs N)`` (clamped to ``>= 0`` by default so negative
    slopes never invert the penalty), and evaluates ``chi2_lam(N) = chi2_np - lam * N``.

    Returns both single-pick ``N*`` (argmin ``chi2_lam``) and top-``top_frac``
    lowest-``chi2_lam`` cluster statistics.
    """
    valid = scale_df[(scale_df["n"] > p) & np.isfinite(scale_df["sse"])].sort_values("n").reset_index(drop=True)
    n_valid = len(valid)
    if n_valid == 0:
        return {
            "n_valid": 0,
            "lam_raw": float("nan"),
            "lam_used": float("nan"),
            "n_star": float("nan"),
            "n_top15_med": float("nan"),
            "k_top15": 0,
            "single_box": False,
            "top15_box_conf": float("nan"),
            "fixed_box_conf": float("nan"),
        }

    ns = valid["n"].to_numpy(dtype=float)
    sse = valid["sse"].to_numpy(dtype=float)
    box = valid["box"].to_numpy(dtype=bool)
    chi_np = sse / np.maximum(ns - float(p), 1.0)

    if n_valid >= 3 and np.std(ns) > 0:
        lam_raw = float(np.polyfit(ns, chi_np, 1)[0])
    else:
        lam_raw = 0.0
    lam_used = max(0.0, lam_raw) if clamp_lambda else lam_raw
    chi_lam = chi_np - lam_used * ns

    order = np.argsort(chi_lam, kind="mergesort")
    best_i = int(order[0])
    k_top = max(1, int(math.ceil(float(top_frac) * n_valid)))
    top_idx = order[:k_top]

    return {
        "n_valid": int(n_valid),
        "lam_raw": lam_raw,
        "lam_used": lam_used,
        "n_star": float(ns[best_i]),
        "n_top15_med": float(np.median(ns[top_idx])),
        "k_top15": int(k_top),
        "single_box": bool(box[best_i]),
        "top15_box_conf": float(np.mean(box[top_idx])),
        "fixed_box_conf": float(np.mean(box)),
    }


def evaluate_asof_selectors(
    win_df: pd.DataFrame,
    *,
    p: int = LPPLS_P,
    top_frac: float = TOP_CLUSTER_FRAC,
) -> dict[str, Any]:
    """Run scale-stratified Lagrange (single + top15), legacy cross-scale, and fixed-grid on one as-of date."""
    out: dict[str, Any] = {}
    for sc in ("6-12m", "12-24m"):
        sub = win_df[win_df["scale"] == sc]
        res = lagrange_scale_select(sub, p=p, top_frac=top_frac, clamp_lambda=True)
        res_unclamped = lagrange_scale_select(sub, p=p, top_frac=top_frac, clamp_lambda=False)
        out[sc] = {
            **res,
            "n_star_unclamped": res_unclamped["n_star"],
            "single_box_unclamped": res_unclamped["single_box"],
        }

    # Exact legacy cross-scale lagrange_pick from research/features/lppls_rules.py
    if len(win_df):
        tmp = win_df.reset_index(drop=True).copy()
        tmp["date"] = pd.Timestamp("2000-01-01")
        pick_idx = int(lagrange_pick(tmp, p=p).iloc[0])
        out["legacy"] = {
            "n_star": float(tmp.loc[pick_idx, "n"]),
            "scale_picked": str(tmp.loc[pick_idx, "scale"]),
            "single_box": bool(tmp.loc[pick_idx, "box"]),
        }
    else:
        out["legacy"] = {"n_star": float("nan"), "scale_picked": "", "single_box": False}
    return out


# ---------------------------------------------------------------------------
# Synthetic Two-Regime Bubble Generator & 6 Null Generators
# ---------------------------------------------------------------------------

def sample_two_regime_bubble(
    *,
    seed: int,
    total_len: int = 520,
    n_true_range: tuple[int, int] = (155, 225),
    sigma: float = 0.015,
    pre_sigma: float = 0.015,
) -> dict[str, Any]:
    """Generate pre-bubble random walk [0, t1_true) + LPPLS AR(1) bubble [t1_true, total_len-1]."""
    rng = np.random.default_rng(int(seed))
    n_true = int(rng.integers(n_true_range[0], n_true_range[1] + 1))
    t1_true = int(total_len - n_true)

    # LPPLS bubble segment on [0 .. n_true - 1]
    t_b = np.arange(n_true, dtype=float)
    dt_b = float(n_true - 1)
    ahead = float(rng.uniform(10.0, 45.0))
    tc = dt_b + ahead
    m = float(rng.uniform(0.25, 0.75))
    w = float(rng.uniform(6.5, 11.5))
    A = float(np.log(3000.0) + rng.normal(0.0, 0.05))
    rise = float(rng.uniform(0.35, 0.80))
    B = -rise / (tc**m - (tc - dt_b) ** m)
    C = float(rng.uniform(0.4, 0.95) * m * abs(B) / w)
    ph = float(rng.uniform(0.0, 2.0 * np.pi))
    C1, C2 = C * math.cos(ph), C * math.sin(ph)

    X_b = core.design(t_b, tc, m, w, allow_inside=False)
    y_bub_clean = X_b @ np.array([A, B, C1, C2], dtype=float)
    y_bub = y_bub_clean + make_noise(n_true, sigma, "ar1", rng)

    # Pre-bubble calm / mild-drift random walk ending continuously at y_bub[0].
    pre_drift = float(rng.uniform(-0.0008, 0.0002))
    pre_rets = pre_drift + pre_sigma * rng.standard_normal(t1_true)
    # Build backwards from y_bub[0] so transition at t1_true is continuous (no artificial price jump).
    y_pre = np.empty(t1_true, dtype=float)
    cur = float(y_bub[0])
    for i in range(t1_true - 1, -1, -1):
        cur = cur - float(pre_rets[i])
        y_pre[i] = cur

    y_full = np.concatenate([y_pre, y_bub])
    return {
        "y": y_full,
        "total_len": int(total_len),
        "t1_true": t1_true,
        "n_true": n_true,
        "tc_local": tc,
        "ahead": ahead,
        "m": m,
        "w": w,
        "sigma": float(sigma),
        "seed": int(seed),
    }


def sample_f4_null(kind: str, *, seed: int, n: int = 520) -> np.ndarray:
    """Generate one of the 6 null types specified in the F4 plan (zero LPPLS bubble)."""
    rng = np.random.default_rng(int(seed))
    t = np.arange(n, dtype=float)
    base = math.log(3000.0)
    if kind == "gbm0":
        return base + np.cumsum(0.02 * rng.standard_normal(n))
    if kind == "gbm_drift":
        return base + np.cumsum(0.004 + 0.02 * rng.standard_normal(n))
    if kind == "power_only":
        dt = float(n - 1)
        tc = dt + float(rng.uniform(5.0, 60.0))
        m = float(rng.uniform(0.2, 0.8))
        rise = float(rng.uniform(0.2, 0.8))
        B = -rise / (tc**m - (tc - dt) ** m)
        X = core.design(t, tc, m, 7.0, allow_inside=False)
        return X @ np.array([base, B, 0.0, 0.0]) + make_noise(n, 0.01, "iid", rng)
    if kind == "ar1":
        r = 0.0005 + make_noise(n, 0.02, "ar1", rng)
        return base + np.cumsum(r)
    if kind == "garch_gbm":
        r = 0.0005 + make_noise(n, 0.02, "garch", rng)
        return base + np.cumsum(r)
    if kind == "student_t_rw":
        df_t = 4.0
        # Standardize Student-t(df=4) to unit variance -> scale to daily sigma = 0.02.
        z = rng.standard_t(df_t, size=n) / math.sqrt(df_t / (df_t - 2.0))
        return base + np.cumsum(0.0005 + 0.02 * z)
    raise ValueError(f"Unknown null kind: {kind!r}")


def _synth_bubble_worker(task: tuple[int, float]) -> dict[str, Any]:
    seed, sigma = task
    b = sample_two_regime_bubble(seed=seed, total_len=520, sigma=sigma)
    win_df = fit_windows_for_asof(b["y"], windows=F4_WINDOWS)
    sel = evaluate_asof_selectors(win_df)
    s6 = sel["6-12m"]
    leg = sel["legacy"]
    n_true = float(b["n_true"])
    return {
        "seed": seed,
        "sigma": sigma,
        "n_true": n_true,
        "t1_true": b["t1_true"],
        "n_star_single": s6["n_star"],
        "n_star_unclamped": s6["n_star_unclamped"],
        "n_star_top15": s6["n_top15_med"],
        "n_star_legacy": leg["n_star"],
        "rel_err_single": abs(s6["n_star"] - n_true) / n_true,
        "rel_err_unclamped": abs(s6["n_star_unclamped"] - n_true) / n_true,
        "rel_err_top15": abs(s6["n_top15_med"] - n_true) / n_true,
        "rel_err_legacy": abs(leg["n_star"] - n_true) / n_true,
        "lam_raw": s6["lam_raw"],
        "single_box": s6["single_box"],
        "top15_box_conf": s6["top15_box_conf"],
        "fixed_box_conf": s6["fixed_box_conf"],
        "legacy_box": leg["single_box"],
    }


def _synth_null_worker(task: tuple[str, int]) -> dict[str, Any]:
    kind, seed = task
    y = sample_f4_null(kind, seed=seed, n=520)
    win_df = fit_windows_for_asof(y, windows=F4_WINDOWS)
    sel = evaluate_asof_selectors(win_df)
    row: dict[str, Any] = {"null_kind": kind, "seed": seed}
    for sc, tag in (("6-12m", "s6"), ("12-24m", "s12")):
        row[f"{tag}_fixed_conf"] = sel[sc]["fixed_box_conf"]
        row[f"{tag}_top15_conf"] = sel[sc]["top15_box_conf"]
        row[f"{tag}_single_box"] = float(sel[sc]["single_box"])
        row[f"{tag}_lam_raw"] = sel[sc]["lam_raw"]
    row["legacy_box"] = float(sel["legacy"]["single_box"])
    return row


def summarize_f4_synthetic(bub_df: pd.DataFrame, null_df: pd.DataFrame) -> dict[str, Any]:
    """Evaluate F4 synthetic gates: bubble t1* recovery (<20% error) and 6-null FP <= fixed_grid."""
    bub_summary = []
    for label, sub in (
        ("all_bubbles", bub_df),
        ("sigma_0.01", bub_df[bub_df["sigma"] == 0.01]),
        ("sigma_0.02", bub_df[bub_df["sigma"] == 0.02]),
    ):
        if sub.empty:
            continue
        bub_summary.append(
            {
                "group": label,
                "n": int(len(sub)),
                "single_rel_err_med": float(sub["rel_err_single"].median()),
                "single_rel_err_p75": float(sub["rel_err_single"].quantile(0.75)),
                "unclamped_rel_err_med": float(sub["rel_err_unclamped"].median()),
                "top15_rel_err_med": float(sub["rel_err_top15"].median()),
                "legacy_rel_err_med": float(sub["rel_err_legacy"].median()),
                "lam_positive_share": float((sub["lam_raw"] > 0).mean()),
                "single_box_rate": float(sub["single_box"].mean()),
                "top15_alarm_q05": float((sub["top15_box_conf"] >= 0.05).mean()),
                "fixed_alarm_q05": float((sub["fixed_box_conf"] >= 0.05).mean()),
                "legacy_box_rate": float(sub["legacy_box"].mean()),
            }
        )

    null_rows = []
    for kind in NULL_TYPES:
        sub = null_df[null_df["null_kind"] == kind]
        if sub.empty:
            continue
        for sc, tag in (("6-12m", "s6"), ("12-24m", "s12")):
            fx = sub[f"{tag}_fixed_conf"].to_numpy(float)
            t15 = sub[f"{tag}_top15_conf"].to_numpy(float)
            sg = sub[f"{tag}_single_box"].to_numpy(float)
            leg = sub["legacy_box"].to_numpy(float)
            null_rows.append(
                {
                    "null_kind": kind,
                    "scale": sc,
                    "n": int(len(sub)),
                    "fixed_mean_conf": float(np.mean(fx)),
                    "top15_mean_conf": float(np.mean(t15)),
                    "single_mean_conf": float(np.mean(sg)),
                    "legacy_mean_conf": float(np.mean(leg)),
                    "fixed_fp_q05": float(np.mean(fx >= 0.05)),
                    "top15_fp_q05": float(np.mean(t15 >= 0.05)),
                    "single_fp": float(np.mean(sg >= 0.05)),
                    "legacy_fp": float(np.mean(leg >= 0.05)),
                    "fixed_fp_q10": float(np.mean(fx >= 0.10)),
                    "top15_fp_q10": float(np.mean(t15 >= 0.10)),
                }
            )

    all_bub = bub_summary[0]
    single_t1_pass = bool(all_bub["single_rel_err_med"] < 0.20)
    top15_t1_pass = bool(all_bub["top15_rel_err_med"] < 0.20)

    # Null gate: across 6 null types x 2 scales, mean FP(q=0.05) and mean conf <= fixed_grid (+1e-9 tol).
    nd = pd.DataFrame(null_rows)
    single_null_pass = bool(
        (nd["single_fp"].mean() <= nd["fixed_fp_q05"].mean() + 1e-9)
        and (nd["single_mean_conf"].mean() <= nd["fixed_mean_conf"].mean() + 0.005)
    )
    top15_null_pass = bool(
        (nd["top15_fp_q05"].mean() <= nd["fixed_fp_q05"].mean() + 1e-9)
        and (nd["top15_mean_conf"].mean() <= nd["fixed_mean_conf"].mean() + 0.005)
    )

    return {
        "bubble_recovery": bub_summary,
        "null_comparison": null_rows,
        "null_aggregate": {
            "fixed_fp_q05_mean": float(nd["fixed_fp_q05"].mean()),
            "top15_fp_q05_mean": float(nd["top15_fp_q05"].mean()),
            "single_fp_mean": float(nd["single_fp"].mean()),
            "legacy_fp_mean": float(nd["legacy_fp"].mean()),
            "fixed_mean_conf": float(nd["fixed_mean_conf"].mean()),
            "top15_mean_conf": float(nd["top15_mean_conf"].mean()),
            "single_mean_conf": float(nd["single_mean_conf"].mean()),
            "legacy_mean_conf": float(nd["legacy_mean_conf"].mean()),
        },
        "gates": {
            "single_t1_err_lt_20pct": single_t1_pass,
            "top15_t1_err_lt_20pct": top15_t1_pass,
            "single_null_le_fixed": single_null_pass,
            "top15_null_le_fixed": top15_null_pass,
            "f4_single_synth_pass": bool(single_t1_pass and single_null_pass),
            "f4_top15_synth_pass": bool(top15_t1_pass and top15_null_pass),
            "any_f4_synth_pass": bool((single_t1_pass and single_null_pass) or (top15_t1_pass and top15_null_pass)),
        },
    }


# ---------------------------------------------------------------------------
# DEV-Segment 6-Index Evaluation & Circular-Shift Null (2000-2018 Only)
# ---------------------------------------------------------------------------

def compute_dev_top_dates(logp_dev: pd.Series) -> pd.DatetimeIndex:
    """Compute official research.labels.top consensus tops strictly on DEV-truncated logp."""
    lp = logp_dev.to_numpy(dtype=float)
    cal = logp_dev.index
    assert cal.max() <= DEV_END
    hits = epsilon_tops(lp)
    tops = consensus_tops(lp, hits, share=0.5)
    lab = label_top(cal, lp, tops)
    out = []
    for _, end in event_segments(lab["y"]):
        idx = int(cal.get_indexer([end])[0])
        if 0 <= idx + 1 < len(cal):
            out.append(cal[idx + 1])
    return pd.DatetimeIndex(out)


def alarm_metrics(alarm: np.ndarray, tpos: np.ndarray, gpos: np.ndarray, horizon: int = DEV_HORIZON) -> tuple[float, float]:
    """Exact A1 (precision within H trading days) and A2 (recall within H trading days)."""
    al = np.asarray(alarm, dtype=bool)
    if al.sum() == 0 or len(tpos) == 0:
        return float("nan"), float("nan")
    ap = gpos[al]
    nxt = np.searchsorted(tpos, ap, side="right")
    hit = (nxt < len(tpos)) & (tpos[np.minimum(nxt, len(tpos) - 1)] - ap <= horizon)
    a1 = float(hit.mean())
    prev = np.searchsorted(ap, tpos, side="left") - 1
    ok = (prev >= 0) & (tpos - ap[np.maximum(prev, 0)] <= horizon)
    return a1, float(ok.mean())


def circular_shift_null(
    alarm: np.ndarray,
    tpos: np.ndarray,
    gpos: np.ndarray,
    *,
    horizon: int = DEV_HORIZON,
    n_perm: int = N_PERM,
    min_shift_days: int = MIN_SHIFT_DAYS,
    seed: int = 0,
) -> np.ndarray:
    """Circular-shift null preserving alarm autocorrelation and frequency (matching exp18_dev_eval)."""
    n = len(alarm)
    step = max(1, int(np.median(np.diff(gpos)))) if len(gpos) > 1 else 1
    lo_shift = max(1, min_shift_days // step)
    hi_shift = n - lo_shift
    if hi_shift <= lo_shift:
        lo_shift, hi_shift = 1, max(2, n - 1)
    rng = np.random.default_rng(int(seed))
    out = np.empty((int(n_perm), 2), dtype=float)
    for b in range(int(n_perm)):
        k = int(rng.integers(lo_shift, hi_shift))
        out[b] = alarm_metrics(np.roll(alarm, k), tpos, gpos, horizon)
    return out


def _dev_date_worker(task: tuple[str, str, int, np.ndarray]) -> dict[str, Any]:
    sym, asof_str, end_idx, y_slice = task
    win_df = fit_windows_for_asof(y_slice, windows=F4_WINDOWS)
    sel = evaluate_asof_selectors(win_df)
    return {
        "symbol": sym,
        "date": asof_str,
        "end_idx": int(end_idx),
        "fixed__6-12m": sel["6-12m"]["fixed_box_conf"],
        "top15__6-12m": sel["6-12m"]["top15_box_conf"],
        "single__6-12m": float(sel["6-12m"]["single_box"]),
        "fixed__12-24m": sel["12-24m"]["fixed_box_conf"],
        "top15__12-24m": sel["12-24m"]["top15_box_conf"],
        "single__12-24m": float(sel["12-24m"]["single_box"]),
        "legacy__all": float(sel["legacy"]["single_box"]),
        "n_star__6-12m": sel["6-12m"]["n_star"],
        "n_star__12-24m": sel["12-24m"]["n_star"],
        "n_star__legacy": sel["legacy"]["n_star"],
    }


def evaluate_dev_arms(
    dev_scores: pd.DataFrame,
    series_map: dict[str, pd.Series],
    *,
    horizon: int = DEV_HORIZON,
    n_perm: int = N_PERM,
) -> dict[str, Any]:
    """Evaluate fixed_grid, lag_top15, lag_single, and lag_legacy on DEV (full + ex-2007/08/14/15)."""
    arms: list[tuple[str, str, str, tuple[float, ...]]] = [
        ("fixed_grid", "6-12m", "fixed__6-12m", DEV_THRESHOLDS),
        ("fixed_grid", "12-24m", "fixed__12-24m", DEV_THRESHOLDS),
        ("lag_top15", "6-12m", "top15__6-12m", DEV_THRESHOLDS),
        ("lag_top15", "12-24m", "top15__12-24m", DEV_THRESHOLDS),
        ("lag_single", "6-12m", "single__6-12m", (0.5,)),
        ("lag_single", "12-24m", "single__12-24m", (0.5,)),
        ("lag_legacy", "cross", "legacy__all", (0.5,)),
    ]

    rows: list[dict[str, Any]] = []
    for sym in DEV_INDEXES:
        sub = dev_scores[dev_scores["symbol"] == sym].copy()
        if sub.empty:
            continue
        sub["ts"] = pd.to_datetime(sub["date"])
        sub = sub.sort_values("ts").reset_index(drop=True)
        logp = series_map[sym]
        cal = logp.index
        tops = compute_dev_top_dates(logp)

        for sample_name in ("full", "ex"):
            keep = np.ones(len(sub), dtype=bool) if sample_name == "full" else ~sub["ts"].dt.year.isin(EX_BUBBLE_YEARS).to_numpy()
            grid_dates = pd.DatetimeIndex(sub.loc[keep, "ts"])
            if len(grid_dates) < 10:
                continue
            gpos = cal.get_indexer(grid_dates)
            tt = tops if sample_name == "full" else tops[~tops.year.isin(EX_BUBBLE_YEARS)]
            tpos = np.sort(cal.get_indexer(tt))
            tpos = tpos[(tpos >= gpos.min()) & (tpos <= gpos.max() + horizon)]

            for arm, sc, col, qs in arms:
                vals = sub.loc[keep, col].fillna(0.0).to_numpy(dtype=float)
                for q in qs:
                    alarm = vals >= q
                    n_al = int(alarm.sum())
                    seed = int(zlib.crc32(f"{sym}|{arm}|{sc}|{q}|{sample_name}".encode()))
                    if n_al < 3 or len(tpos) == 0:
                        rows.append(
                            {
                                "symbol": sym,
                                "arm": arm,
                                "scale": sc,
                                "sample": sample_name,
                                "q": float(q),
                                "n_dates": int(len(grid_dates)),
                                "n_alarm": n_al,
                                "n_top": int(len(tpos)),
                                "A1": float("nan"),
                                "A1_null": float("nan"),
                                "A1_p": float("nan"),
                                "A2": float("nan"),
                                "A2_null": float("nan"),
                                "A2_p": float("nan"),
                            }
                        )
                        continue
                    a1, a2 = alarm_metrics(alarm, tpos, gpos, horizon)
                    nu = circular_shift_null(alarm, tpos, gpos, horizon=horizon, n_perm=n_perm, seed=seed)
                    rows.append(
                        {
                            "symbol": sym,
                            "arm": arm,
                            "scale": sc,
                            "sample": sample_name,
                            "q": float(q),
                            "n_dates": int(len(grid_dates)),
                            "n_alarm": n_al,
                            "n_top": int(len(tpos)),
                            "A1": a1,
                            "A1_null": float(np.nanmean(nu[:, 0])),
                            "A1_p": float(np.nanmean(nu[:, 0] >= a1)),
                            "A2": a2,
                            "A2_null": float(np.nanmean(nu[:, 1])),
                            "A2_p": float(np.nanmean(nu[:, 1] >= a2)),
                        }
                    )

    tab = pd.DataFrame(rows)
    # Aggregate per-arm summary (full DEV & ex-bubble DEV) + per-index ex-bubble gate (>= 4/6 indices beat null).
    per_index_ex: list[dict[str, Any]] = []
    ex_valid = tab[(tab["sample"] == "ex") & tab["A1"].notna()].copy()
    ex_valid["lift"] = ex_valid["A1"] - ex_valid["A1_null"]
    for arm in ("fixed_grid", "lag_top15", "lag_single", "lag_legacy"):
        for sym in DEV_INDEXES:
            s = ex_valid[(ex_valid["arm"] == arm) & (ex_valid["symbol"] == sym)]
            if s.empty:
                per_index_ex.append(
                    {
                        "arm": arm,
                        "symbol": sym,
                        "n_cfg": 0,
                        "n_alarm_med": 0.0,
                        "A1_med": float("nan"),
                        "A1_null_med": float("nan"),
                        "lift_med": float("nan"),
                        "p_med": float("nan"),
                        "pass_null": False,
                    }
                )
            else:
                lift_m = float(s["lift"].median())
                p_m = float(s["A1_p"].median())
                per_index_ex.append(
                    {
                        "arm": arm,
                        "symbol": sym,
                        "n_cfg": int(len(s)),
                        "n_alarm_med": float(s["n_alarm"].median()),
                        "A1_med": float(s["A1"].median()),
                        "A1_null_med": float(s["A1_null"].median()),
                        "lift_med": lift_m,
                        "p_med": p_m,
                        "pass_null": bool(lift_m > 0.0 and p_m <= 0.05),
                    }
                )

    per_ex_df = pd.DataFrame(per_index_ex)
    arm_summary: list[dict[str, Any]] = []
    for arm in ("fixed_grid", "lag_top15", "lag_single", "lag_legacy"):
        full_s = tab[(tab["sample"] == "full") & (tab["arm"] == arm) & tab["A1"].notna()]
        ex_s = tab[(tab["sample"] == "ex") & (tab["arm"] == arm) & tab["A1"].notna()]
        p_idx = per_ex_df[per_ex_df["arm"] == arm]
        n_pass = int(p_idx["pass_null"].sum())
        arm_summary.append(
            {
                "arm": arm,
                "full_n_cfg": int(len(full_s)),
                "full_n_alarm_med": float(full_s["n_alarm"].median()) if len(full_s) else 0.0,
                "full_A1_med": float(full_s["A1"].median()) if len(full_s) else float("nan"),
                "full_A1_null_med": float(full_s["A1_null"].median()) if len(full_s) else float("nan"),
                "full_A2_med": float(full_s["A2"].median()) if len(full_s) else float("nan"),
                "full_A1_p_med": float(full_s["A1_p"].median()) if len(full_s) else float("nan"),
                "ex_n_cfg": int(len(ex_s)),
                "ex_n_alarm_med": float(ex_s["n_alarm"].median()) if len(ex_s) else 0.0,
                "ex_A1_med": float(ex_s["A1"].median()) if len(ex_s) else float("nan"),
                "ex_A1_null_med": float(ex_s["A1_null"].median()) if len(ex_s) else float("nan"),
                "ex_A2_med": float(ex_s["A2"].median()) if len(ex_s) else float("nan"),
                "ex_A1_p_med": float(ex_s["A1_p"].median()) if len(ex_s) else float("nan"),
                "ex_indices_pass_null": n_pass,
                "dev_gate_pass": bool(n_pass >= 4),
            }
        )

    # Also summarize per-scale at q=0.05 (fixed_grid & lag_top15) and binary (lag_single & lag_legacy) on full DEV.
    by_scale_rows = []
    for arm, sc, q_pick in (
        ("fixed_grid", "6-12m", 0.05),
        ("fixed_grid", "12-24m", 0.05),
        ("lag_top15", "6-12m", 0.05),
        ("lag_top15", "12-24m", 0.05),
        ("lag_single", "6-12m", 0.5),
        ("lag_single", "12-24m", 0.5),
        ("lag_legacy", "cross", 0.5),
    ):
        for samp in ("full", "ex"):
            s = tab[(tab["arm"] == arm) & (tab["scale"] == sc) & (tab["q"] == q_pick) & (tab["sample"] == samp)]
            sv = s.dropna(subset=["A1"])
            by_scale_rows.append(
                {
                    "sample": samp,
                    "arm": arm,
                    "scale": sc,
                    "q": q_pick,
                    "n_sym_valid": int(len(sv)),
                    "n_alarm_sum": int(s["n_alarm"].sum()),
                    "A1_mean": float(sv["A1"].mean()) if len(sv) else float("nan"),
                    "A1_null_mean": float(sv["A1_null"].mean()) if len(sv) else float("nan"),
                    "A2_mean": float(sv["A2"].mean()) if len(sv) else float("nan"),
                    "A1_p_med": float(sv["A1_p"].median()) if len(sv) else float("nan"),
                }
            )

    return {
        "arm_summary": arm_summary,
        "per_index_ex": per_index_ex,
        "by_scale": by_scale_rows,
    }


# ---------------------------------------------------------------------------
# End-to-End F4 Orchestrator
# ---------------------------------------------------------------------------

def run_f4(
    *,
    workers: int = 12,
    n_bubbles: int = 40,
    n_null_seeds: int = 30,
    dev_step: int = DEFAULT_DEV_STEP,
    n_perm: int = N_PERM,
    quick: bool = False,
    frozen_root: Path | None = None,
) -> dict[str, Any]:
    t_start = time.perf_counter()
    eff_bub = 8 if quick else int(n_bubbles)
    eff_null = 5 if quick else int(n_null_seeds)
    eff_step = 80 if quick else int(dev_step)
    eff_perm = 200 if quick else int(n_perm)

    # Prepare synthetic tasks
    half = max(1, eff_bub // 2)
    bub_tasks = [(1000 + i, 0.01) for i in range(half)] + [(2000 + i, 0.02) for i in range(eff_bub - half)]
    null_tasks = [(kind, 5000 + idx * 100 + s) for idx, kind in enumerate(NULL_TYPES) for s in range(eff_null)]

    # Prepare DEV tasks (strictly <= 2018-12-31)
    series_map = {sym: load_dev_logp(sym, frozen_root=frozen_root) for sym in DEV_INDEXES}
    max_w = max(F4_WINDOWS)
    dev_tasks = []
    for sym in DEV_INDEXES:
        logp = series_map[sym]
        cal = logp.index
        lp = logp.to_numpy(dtype=float)
        eligible = np.where((cal >= DEV_START) & (cal <= DEV_END) & (np.arange(len(cal)) + 1 >= max_w))[0]
        picked = eligible[::eff_step]
        for end_idx in picked:
            asof = pd.Timestamp(cal[int(end_idx)])
            assert DEV_START <= asof <= DEV_END
            dev_tasks.append((sym, str(asof.date()), int(end_idx), lp[: int(end_idx) + 1]))

    eff_w = max(1, int(workers))
    pool = ProcessPoolExecutor(max_workers=eff_w) if eff_w > 1 else None
    try:
        # 1) Synthetic Gate
        t0 = time.perf_counter()
        print(f"[F4-synth] running {len(bub_tasks)} bubbles + {len(null_tasks)} nulls on {eff_w} workers...", flush=True)
        if pool is not None:
            bub_rows = list(pool.map(_synth_bubble_worker, bub_tasks))
            null_rows = list(pool.map(_synth_null_worker, null_tasks))
        else:
            bub_rows = [_synth_bubble_worker(t) for t in bub_tasks]
            null_rows = [_synth_null_worker(t) for t in null_tasks]
        synth_sec = time.perf_counter() - t0
        bub_df = pd.DataFrame(bub_rows)
        null_df = pd.DataFrame(null_rows)
        synth_summary = summarize_f4_synthetic(bub_df, null_df)
        print(
            f"[F4-synth] done in {synth_sec:.1f}s | gates={synth_summary['gates']}",
            flush=True,
        )

        # 2) DEV-Set Evaluation (2000-2018, 6 indices; explicitly tagged as Gate vs Diagnostic)
        t1 = time.perf_counter()
        print(
            f"[F4-dev] running {len(dev_tasks)} DEV as-of dates x {len(F4_WINDOWS)} windows "
            f"= {len(dev_tasks) * len(F4_WINDOWS)} fits on {eff_w} workers...",
            flush=True,
        )
        if pool is not None:
            dev_rows = list(pool.map(_dev_date_worker, dev_tasks, chunksize=4))
        else:
            dev_rows = [_dev_date_worker(t) for t in dev_tasks]
        dev_scan_sec = time.perf_counter() - t1
        print(f"[F4-dev] fits done in {dev_scan_sec:.1f}s; running circular-shift null ({eff_perm} perms)...", flush=True)
    finally:
        if pool is not None:
            pool.shutdown(wait=True)

    t2 = time.perf_counter()
    dev_scores = pd.DataFrame(dev_rows)
    dev_eval = evaluate_dev_arms(dev_scores, series_map, horizon=DEV_HORIZON, n_perm=eff_perm)
    dev_eval_sec = time.perf_counter() - t2
    total_sec = time.perf_counter() - t_start
    print(f"[F4] all done in {total_sec:.1f}s", flush=True)

    dev_status = (
        "dev_gate_active"
        if synth_summary["gates"]["any_f4_synth_pass"]
        else "diagnostic_only_synth_gate_failed"
    )
    return {
        "meta": {
            "frozen_root": str(resolve_frozen_root(frozen_root)),
            "dev_range": [str(DEV_START.date()), str(DEV_END.date())],
            "indexes": list(DEV_INDEXES),
            "windows_6_12m": list(F4_WIN_6_12M),
            "windows_12_24m": list(F4_WIN_12_24M),
            "n_bubbles": len(bub_tasks),
            "n_null_seeds_per_type": eff_null,
            "dev_step": eff_step,
            "n_dev_dates": len(dev_tasks),
            "n_dev_window_fits": len(dev_tasks) * len(F4_WINDOWS),
            "n_perm": eff_perm,
            "dev_eval_status": dev_status,
            "workers": eff_w,
            "quick": bool(quick),
            "runtime_seconds": {
                "synth": round(synth_sec, 2),
                "dev_fits": round(dev_scan_sec, 2),
                "dev_null_eval": round(dev_eval_sec, 2),
                "total": round(total_sec, 2),
            },
        },
        "synthetic": synth_summary,
        "dev": dev_eval,
    }


def _json_clean(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _json_clean(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_json_clean(v) for v in obj]
    if isinstance(obj, (np.floating, float)):
        val = float(obj)
        return val if math.isfinite(val) else None
    if isinstance(obj, (np.integer, int)):
        return int(obj)
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    return obj


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--n-bubbles", type=int, default=40)
    ap.add_argument("--n-null-seeds", type=int, default=30)
    ap.add_argument("--dev-step", type=int, default=DEFAULT_DEV_STEP)
    ap.add_argument("--n-perm", type=int, default=N_PERM)
    ap.add_argument("--quick", action="store_true", help="Fast smoke run")
    ap.add_argument("--out-json", type=Path, default=None)
    args = ap.parse_args(argv)

    res = _json_clean(
        run_f4(
            workers=args.workers,
            n_bubbles=args.n_bubbles,
            n_null_seeds=args.n_null_seeds,
            dev_step=args.dev_step,
            n_perm=args.n_perm,
            quick=args.quick,
        )
    )
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    b0 = res["synthetic"]["bubble_recovery"][0]
    print(
        f"\nF4 Synthetic Bubble Recovery (n={b0['n']}): "
        f"single_med={b0['single_rel_err_med']:.3f}, top15_med={b0['top15_rel_err_med']:.3f}, "
        f"legacy_med={b0['legacy_rel_err_med']:.3f}"
    )
    print("F4 Synthetic Gates:", res["synthetic"]["gates"])
    print("\nF4 DEV Arm Summary (2000-2018, 6 indices):")
    for a in res["dev"]["arm_summary"]:
        print(
            f"  {a['arm']:12s} | full A1={a['full_A1_med']} A2={a['full_A2_med']} | "
            f"ex A1={a['ex_A1_med']} null={a['ex_A1_null_med']} p={a['ex_A1_p_med']} | "
            f"ex_pass={a['ex_indices_pass_null']}/6"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
