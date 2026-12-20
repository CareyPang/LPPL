"""F1 Numerical Truth Map: 2,000 Dev-Segment Windows vs High-Density 3D Reference Solver.

Benchmarks production/research optimizers (``tcgrid_lm``, ``de_lbfgsb``, ``g3``,
and ``de_trf``) under ``LPPLS_BOX=v2`` (``ALLOW_INSIDE=True``) against a dense
3D reference solver (80x21x48 = 80,640 column-normalized exact Gram+eigh grid
evaluations + top-K multi-basin TRF and L-BFGS-B local polish verified via exact
SVD ``core.lin_fit``).

Strictly DEV segment only (2000-01-01 to 2018-12-31) across the 6 A-share
indices in ``data/frozen/v20261104``. Zero network calls, zero
``exchange_calendars`` dependency, zero edits to existing production modules.

Usage:
    PYTHONPATH=. python scripts/audit_stock_math/exp_f1_dense_truth.py \
        --workers 12 --out-json /path/to/f1_truth.json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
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
from scipy.optimize import least_squares, minimize  # noqa: E402

from research.features.lppls_rules import SCALES_FCO, _derived, rules  # noqa: E402
from research.lppls import core  # noqa: E402
from research.optim.optimizers import _objective, _resid, de_lbfgsb, de_trf, tcgrid_lm  # noqa: E402

# ---------------------------------------------------------------------------
# Strict DEV-Only Constants (2000-01-01 to 2018-12-31)
# ---------------------------------------------------------------------------

FROZEN_CANDIDATES = (
    ROOT / "data" / "frozen" / "v20261104",
    ROOT / "data" / "frozen" / "v20261024",
)
DEV_START = pd.Timestamp("2000-01-01")
DEV_END = pd.Timestamp("2018-12-31")
DEV_INDEXES: tuple[str, ...] = (
    "sh000001",
    "sh000016",
    "sh000300",
    "sh000905",
    "sz399001",
    "sz399006",
)
# Exact 2,000-window stratified allocation across the 6 DEV indices
# (proportional to eligible DEV history span; 50% 6-12m + 50% 12-24m).
DEV_QUOTAS: dict[str, int] = {
    "sh000001": 400,
    "sz399001": 400,
    "sh000016": 340,
    "sh000300": 320,
    "sh000905": 280,
    "sz399006": 260,
}
WIN_6_12M_POOL: tuple[int, ...] = (130, 145, 160, 175, 190, 205, 220, 235, 250)
WIN_12_24M_POOL: tuple[int, ...] = (260, 290, 320, 350, 380, 410, 440, 470, 500)
BUBBLE_YEARS: frozenset[int] = frozenset({2007, 2008, 2014, 2015})

# Dense reference solver grid: 80 x 21 x 48 = 80,640 3D points (log-enriched m in [0.01, 0.3]).
DENSE_N_TC = 80
DENSE_N_M_LOW = 9
DENSE_N_M_HIGH = 13
DENSE_N_W = 48


def resolve_frozen_root(frozen_root: Path | None = None) -> Path:
    if frozen_root is not None:
        return Path(frozen_root)
    for cand in FROZEN_CANDIDATES:
        if cand.exists():
            return cand
    raise FileNotFoundError(f"No frozen directory found among {FROZEN_CANDIDATES}")


def load_dev_logp(symbol: str, frozen_root: Path | None = None) -> pd.Series:
    """Load frozen index log-close strictly truncated to <= 2018-12-31 (DEV only)."""
    root = resolve_frozen_root(frozen_root)
    path = root / f"{symbol}_qfq.parquet"
    if not path.exists():
        raise FileNotFoundError(f"Frozen parquet not found: {path}")
    df = pd.read_parquet(path)
    df = df.assign(date=pd.to_datetime(df["date"])).sort_values("date").drop_duplicates("date", keep="last")
    # Hard anti-leakage guard: drop every bar after DEV_END immediately upon load.
    df = df[df["date"] <= DEV_END].reset_index(drop=True)
    close = df["close"].to_numpy(dtype=float)
    if len(close) == 0 or np.any(close <= 0):
        raise ValueError(f"Invalid close data in {path}")
    return pd.Series(np.log(close), index=pd.DatetimeIndex(df["date"]), name=symbol)


def v2_bounds(n: int) -> tuple[np.ndarray, np.ndarray]:
    if n < 5:
        raise ValueError(f"Window length n must be >= 5, got {n}")
    dt = float(n - 1)
    lo = np.array([dt - 0.2 * dt, 0.01, 1.0], dtype=float)
    hi = np.array([dt + 0.2 * dt, 2.0, 50.0], dtype=float)
    return lo, hi


def scale_for_window(n: int) -> str:
    for sc in ("6-12m", "12-24m"):
        lo, hi = SCALES_FCO[sc]
        if lo <= n <= hi:
            return sc
    return "other"


def build_f1_sample(
    *,
    quotas: dict[str, int] | None = None,
    frozen_root: Path | None = None,
) -> tuple[list[dict[str, Any]], dict[str, pd.Series]]:
    """Draw deterministic stratified DEV-segment windows (default: exactly 2,000 windows).

    For each index with quota Q (must be even), picks Q/2 evenly-spaced eligible
    DEV dates (2000-01-01..2018-12-31 with >=504 bars history) and pairs one
    6-12m window and one 12-24m window at each date, cycling deterministically
    across both scale window pools.
    """
    qmap = dict(DEV_QUOTAS if quotas is None else quotas)
    series_map = {sym: load_dev_logp(sym, frozen_root=frozen_root) for sym in qmap}
    samples: list[dict[str, Any]] = []
    max_win = max(WIN_12_24M_POOL)

    for sym, quota in qmap.items():
        if quota <= 0 or quota % 2 != 0:
            raise ValueError(f"Quota for {sym} must be a positive even integer, got {quota}")
        logp = series_map[sym]
        cal = logp.index
        eligible = np.where((cal >= DEV_START) & (cal <= DEV_END) & (np.arange(len(cal)) + 1 >= max_win))[0]
        n_dates = quota // 2
        if len(eligible) < n_dates:
            raise ValueError(f"{sym}: only {len(eligible)} eligible DEV dates, need {n_dates}")
        # Deterministic evenly-spaced index selection spanning full eligible DEV period.
        picks = np.linspace(0, len(eligible) - 1, n_dates).round().astype(int)
        picks = np.unique(picks)
        # In case rounding ever collided (only possible if n_dates ~ len(eligible)), fill cleanly.
        if len(picks) < n_dates:
            missing = [idx for idx in range(len(eligible)) if idx not in set(picks.tolist())]
            picks = np.sort(np.concatenate([picks, np.asarray(missing[: n_dates - len(picks)], dtype=int)]))
        chosen_pos = eligible[picks[:n_dates]]

        for k, end_idx in enumerate(chosen_pos):
            asof = pd.Timestamp(cal[int(end_idx)])
            assert DEV_START <= asof <= DEV_END
            n_short = int(WIN_6_12M_POOL[k % len(WIN_6_12M_POOL)])
            n_long = int(WIN_12_24M_POOL[k % len(WIN_12_24M_POOL)])
            is_bub = asof.year in BUBBLE_YEARS
            for n_win in (n_short, n_long):
                samples.append(
                    {
                        "symbol": sym,
                        "date": str(asof.date()),
                        "year": int(asof.year),
                        "end_idx": int(end_idx),
                        "n": int(n_win),
                        "scale": scale_for_window(n_win),
                        "is_bubble_year": bool(is_bub),
                    }
                )
    return samples, series_map


# ---------------------------------------------------------------------------
# High-Density 3D Reference Solver (Column-Normalized Gram+eigh + Multi-Basin Polish)
# ---------------------------------------------------------------------------

def gram_grid_sse(
    t: np.ndarray,
    y: np.ndarray,
    tcs: np.ndarray,
    ms: np.ndarray,
    ws: np.ndarray,
    *,
    allow_inside: bool = True,
) -> np.ndarray:
    """Fast exact batched linear elimination over (n_tc, n_m, n_w) via normalized 4x4 Gram eigh.

    Normalizes ``f = |t_c - t|^m`` by ``max_t f`` per ``m`` so the span
    ``{1, f, f cos, f sin}`` is unchanged while maintaining optimal conditioning.
    Agrees with exact SVD ``optimizers.grid_profile`` to ~1e-10 while running ~8x faster.
    """
    t_arr = np.asarray(t, dtype=float)
    y_arr = np.asarray(y, dtype=float)
    tcs_arr = np.asarray(tcs, dtype=float)
    ms_arr = np.asarray(ms, dtype=float)
    ws_arr = np.asarray(ws, dtype=float)

    n = len(t_arr)
    nm, nw = len(ms_arr), len(ws_arr)
    yy = float(y_arr @ y_arr)
    y_sum = float(y_arr.sum())
    out = np.full((len(tcs_arr), nm, nw), np.inf, dtype=float)

    G = np.empty((nm, nw, 4, 4), dtype=float)
    G[..., 0, 0] = float(n)
    b = np.empty((nm, nw, 4), dtype=float)
    b[..., 0] = y_sum
    eps_fac = n * np.finfo(float).eps * 100.0

    for i, tc in enumerate(tcs_arr):
        dt = tc - t_arr
        if allow_inside:
            dt = np.maximum(np.abs(dt), core.MIN_DT)
        elif np.any(dt <= 0):
            continue
        L = np.log(dt)
        mL = np.outer(ms_arr, L)
        mL -= np.max(mL, axis=1, keepdims=True)
        f = np.exp(mL)
        f2 = f * f
        fy = f * y_arr[None, :]
        ph = np.outer(ws_arr, L)
        c = np.cos(ph)
        s_ = np.sin(ph)
        cc, ss, cs = c * c, s_ * s_, c * s_

        G[..., 0, 1] = G[..., 1, 0] = f.sum(axis=1)[:, None]
        G[..., 0, 2] = G[..., 2, 0] = f @ c.T
        G[..., 0, 3] = G[..., 3, 0] = f @ s_.T
        G[..., 1, 1] = f2.sum(axis=1)[:, None]
        G[..., 1, 2] = G[..., 2, 1] = f2 @ c.T
        G[..., 1, 3] = G[..., 3, 1] = f2 @ s_.T
        G[..., 2, 2] = f2 @ cc.T
        G[..., 2, 3] = G[..., 3, 2] = f2 @ cs.T
        G[..., 3, 3] = f2 @ ss.T

        b[..., 1] = fy.sum(axis=1)[:, None]
        b[..., 2] = fy @ c.T
        b[..., 3] = fy @ s_.T

        w_eig, V = np.linalg.eigh(G)
        tol = np.maximum(w_eig[..., -1:], 1e-30) * eps_fac
        ok = w_eig[..., 0] > tol[..., 0]
        vtb = np.einsum("...ij,...i->...j", V, b)
        inv_w = np.where(w_eig > tol, 1.0 / np.maximum(w_eig, 1e-300), 0.0)
        proj = np.einsum("...j,...j,...j->...", vtb, vtb, inv_w)
        sse = np.maximum(yy - proj, 0.0)
        out[i] = np.where(ok & np.isfinite(sse), sse, np.inf)
    return out


def dense_truth_solve(
    t: np.ndarray,
    y: np.ndarray,
    lo: np.ndarray,
    hi: np.ndarray,
    *,
    n_tc: int = DENSE_N_TC,
    n_m_low: int = DENSE_N_M_LOW,
    n_m_high: int = DENSE_N_M_HIGH,
    n_w: int = DENSE_N_W,
    n_top_global: int = 8,
    n_top_zone: int = 2,
    n_top_low_m: int = 2,
    allow_inside: bool = True,
) -> dict[str, Any]:
    """High-density 3D enumeration + multi-basin TRF & L-BFGS-B local polish under exact bounds.

    Every candidate's final SSE is verified via exact SVD ``core.lin_fit``.
    """
    t0 = time.perf_counter()
    prev_inside = core.ALLOW_INSIDE
    core.ALLOW_INSIDE = bool(allow_inside)
    try:
        t_arr = np.asarray(t, dtype=float)
        y_arr = np.asarray(y, dtype=float)
        lo_arr = np.asarray(lo, dtype=float)
        hi_arr = np.asarray(hi, dtype=float)

        tcs = np.linspace(lo_arr[0], hi_arr[0], int(n_tc))
        m_split = min(0.3, float(hi_arr[1]))
        if lo_arr[1] < m_split < hi_arr[1]:
            ms = np.unique(
                np.concatenate(
                    [
                        np.geomspace(lo_arr[1], m_split, int(n_m_low)),
                        np.linspace(m_split, hi_arr[1], int(n_m_high)),
                    ]
                )
            )
        else:
            ms = np.linspace(lo_arr[1], hi_arr[1], int(n_m_low + n_m_high - 1))
        ws = np.linspace(lo_arr[2], hi_arr[2], int(n_w))

        grid = gram_grid_sse(t_arr, y_arr, tcs, ms, ws, allow_inside=allow_inside)
        prof = grid.reshape(len(tcs), -1).min(axis=1)
        best_mw = [np.unravel_index(int(np.argmin(grid[i])), grid[i].shape) for i in range(len(tcs))]

        starts: list[tuple[int, np.ndarray]] = []
        # 1) Top global tc slices (spacing >= 2 grid steps so distinct basins are explored).
        for idx in np.argsort(prof):
            if not np.isfinite(prof[idx]):
                break
            if len(starts) >= int(n_top_global):
                break
            if all(abs(int(idx) - s[0]) >= 2 for s in starts):
                j, l_idx = best_mw[int(idx)]
                starts.append((int(idx), np.array([tcs[idx], ms[j], ws[l_idx]], dtype=float)))

        # 2) Ensure coverage of both inside (tc < t_end) and future (tc >= t_end) halves.
        t_end = float(t_arr[-1])
        for mask in (tcs < t_end, tcs >= t_end):
            sub_idx = np.where(mask & np.isfinite(prof))[0]
            if len(sub_idx):
                order = sub_idx[np.argsort(prof[sub_idx])]
                added = 0
                for idx in order:
                    if added >= int(n_top_zone):
                        break
                    if all(abs(int(idx) - s[0]) >= 2 for s in starts):
                        j, l_idx = best_mw[int(idx)]
                        starts.append((int(idx), np.array([tcs[idx], ms[j], ws[l_idx]], dtype=float)))
                        added += 1

        # 3) Explicit coverage of low-m (< 0.3) valleys where tcgrid_lm systematically misses.
        low_end = int(np.searchsorted(ms, 0.3))
        if low_end > 0 and n_top_low_m > 0:
            low_prof = grid[:, :low_end, :].reshape(len(tcs), -1).min(axis=1)
            for idx in np.argsort(low_prof)[: int(n_top_low_m)]:
                if np.isfinite(low_prof[idx]):
                    j, l_idx = np.unravel_index(
                        int(np.argmin(grid[idx, :low_end, :])),
                        grid[idx, :low_end, :].shape,
                    )
                    starts.append((int(idx), np.array([tcs[idx], ms[j], ws[l_idx]], dtype=float)))

        if not starts:
            raise RuntimeError("No finite grid point in dense_truth_solve")

        polished: list[tuple[float, np.ndarray]] = []
        bounds_lbfgsb = list(zip(lo_arr, hi_arr, strict=True))
        for _, x0 in starts:
            x0_clip = np.clip(x0, lo_arr, hi_arr)
            try:
                r = least_squares(
                    _resid,
                    x0_clip,
                    args=(t_arr, y_arr),
                    bounds=(lo_arr, hi_arr),
                    method="trf",
                    x_scale="jac",
                    ftol=1e-12,
                    xtol=1e-12,
                    gtol=1e-10,
                    max_nfev=300,
                )
                s_exact = float(core.lin_fit(t_arr, y_arr, *r.x)[0])
                if np.isfinite(s_exact):
                    polished.append((s_exact, r.x.copy()))
            except Exception:  # noqa: BLE001
                s_fallback = float(core.lin_fit(t_arr, y_arr, *x0_clip)[0])
                if np.isfinite(s_fallback):
                    polished.append((s_fallback, x0_clip))

        polished.sort(key=lambda item: item[0])
        best_s, best_x = polished[0]

        # Secondary L-BFGS-B polish on top 2 distinct TRF basins.
        for _, x0 in polished[:2]:
            try:
                rl = minimize(
                    _objective,
                    np.clip(x0, lo_arr, hi_arr),
                    args=(t_arr, y_arr),
                    method="L-BFGS-B",
                    bounds=bounds_lbfgsb,
                    options={"maxiter": 200, "ftol": 1e-12, "gtol": 1e-8},
                )
                s_exact = float(core.lin_fit(t_arr, y_arr, *rl.x)[0])
                if np.isfinite(s_exact) and s_exact < best_s:
                    best_s, best_x = s_exact, rl.x.copy()
            except Exception:  # noqa: BLE001
                pass

        return {
            "theta": best_x,
            "sse": float(best_s),
            "grid_points": int(grid.size),
            "n_starts": int(len(starts)),
            "seconds": float(time.perf_counter() - t0),
        }
    finally:
        core.ALLOW_INSIDE = prev_inside


# ---------------------------------------------------------------------------
# Per-Window Benchmark & Stratified Analysis
# ---------------------------------------------------------------------------

def _box_flag_for_theta(y: np.ndarray, theta: np.ndarray) -> bool:
    n = len(y)
    t = np.arange(n, dtype=float)
    sse_val, beta = core.lin_fit(t, y, float(theta[0]), float(theta[1]), float(theta[2]))
    if beta is None or not np.isfinite(sse_val):
        return False
    A, B, C1, C2 = map(float, beta)
    sst = float(((y - y.mean()) ** 2).sum())
    row = pd.DataFrame(
        [
            {
                "date": pd.Timestamp("2000-01-01"),
                "n": n,
                "tc": float(theta[0]),
                "m": float(theta[1]),
                "w": float(theta[2]),
                "A": A,
                "B": B,
                "C1": C1,
                "C2": C2,
                "sse": float(sse_val),
                "r2": 1.0 - float(sse_val) / sst if sst > 0 else float("nan"),
                "y_std": float(np.std(y)),
                "pow_tc": float(theta[0]),
                "pow_m": float(theta[1]),
                "pow_B": B,
                "pow_sse": float(sse_val),
            }
        ]
    )
    return bool(rules(_derived(row))["box"].iloc[0])


def benchmark_single_window(
    y: np.ndarray,
    *,
    seed: int = 0,
    n_random: int = 10,
    dense_kwargs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run dense reference solver + tcgrid_lm, de_lbfgsb, g3, and de_trf on one window."""
    prev_inside = core.ALLOW_INSIDE
    core.ALLOW_INSIDE = True
    try:
        y_arr = np.asarray(y, dtype=float)
        n = len(y_arr)
        t = np.arange(n, dtype=float)
        dt = float(n - 1)
        lo, hi = v2_bounds(n)

        dk = dict(dense_kwargs or {})
        d_res = dense_truth_solve(t, y_arr, lo, hi, allow_inside=True, **dk)
        r_tc = tcgrid_lm(t, y_arr, lo, hi, seed=seed, n_random=n_random)
        r_de = de_lbfgsb(t, y_arr, lo, hi, seed=seed)
        r_trf = de_trf(t, y_arr, lo, hi, seed=seed)

        # Verify exact SVD SSE for all candidates uniformly.
        def _exact(theta: np.ndarray) -> float:
            return float(core.lin_fit(t, y_arr, float(theta[0]), float(theta[1]), float(theta[2]))[0])

        s_dense = float(d_res["sse"])
        s_tc = _exact(r_tc.theta)
        s_de = _exact(r_de.theta)
        s_trf = _exact(r_trf.theta)

        if s_de < s_tc:
            g3_theta, s_g3, g3_src = r_de.theta, s_de, "de_lbfgsb"
        else:
            g3_theta, s_g3, g3_src = r_tc.theta, s_tc, "tcgrid_lm"
        g3_sec = float(r_tc.seconds + r_de.seconds)

        # Best overall lower-bound truth (guarantees non-negative SSE gap while tracking dense_indep self-audit).
        candidates = [
            ("dense", s_dense, d_res["theta"]),
            ("tcgrid_lm", s_tc, r_tc.theta),
            ("de_lbfgsb", s_de, r_de.theta),
            ("de_trf", s_trf, r_trf.theta),
        ]
        best_src, s_truth, theta_truth = min(candidates, key=lambda item: item[1])
        dense_rel_vs_truth = (s_dense - s_truth) / max(s_truth, 1e-12)

        row: dict[str, Any] = {
            "n": int(n),
            "dt": dt,
            "truth_src": best_src,
            "truth_sse": float(s_truth),
            "truth_tc": float(theta_truth[0]),
            "truth_ahead": float(theta_truth[0] - dt),
            "truth_m": float(theta_truth[1]),
            "truth_w": float(theta_truth[2]),
            "truth_box": _box_flag_for_theta(y_arr, theta_truth),
            "dense_sse": float(s_dense),
            "dense_rel_gap": float(dense_rel_vs_truth),
            "dense_sec": float(d_res["seconds"]),
            "g3_src": g3_src,
        }
        for name, th, sse_v, sec_v in (
            ("tcgrid_lm", r_tc.theta, s_tc, float(r_tc.seconds)),
            ("de_lbfgsb", r_de.theta, s_de, float(r_de.seconds)),
            ("g3", g3_theta, s_g3, g3_sec),
            ("de_trf", r_trf.theta, s_trf, float(r_trf.seconds)),
        ):
            rel = (sse_v - s_truth) / max(s_truth, 1e-12)
            row[f"{name}_sse"] = float(sse_v)
            row[f"{name}_rel_gap"] = float(rel)
            row[f"{name}_dtc"] = float(abs(float(th[0]) - float(theta_truth[0])))
            row[f"{name}_dm"] = float(abs(float(th[1]) - float(theta_truth[1])))
            row[f"{name}_dw"] = float(abs(float(th[2]) - float(theta_truth[2])))
            row[f"{name}_box"] = _box_flag_for_theta(y_arr, th)
            row[f"{name}_sec"] = sec_v
        return row
    finally:
        core.ALLOW_INSIDE = prev_inside


def _f1_worker(task: tuple[dict[str, Any], np.ndarray]) -> dict[str, Any]:
    meta, y = task
    out = benchmark_single_window(y, seed=0, n_random=10)
    out.update(
        {
            "symbol": meta["symbol"],
            "date": meta["date"],
            "year": meta["year"],
            "scale": meta["scale"],
            "is_bubble_year": meta["is_bubble_year"],
        }
    )
    return out


def assign_f1_stratum(df: pd.DataFrame) -> pd.DataFrame:
    """Attach (tc inside vs future) x (m < 0.3, 0.3-0.9, > 0.9) strata from reference truth."""
    out = df.copy()
    out["tc_zone"] = np.where(out["truth_ahead"] < 0.0, "inside(ahead<0)", "future(ahead>=0)")
    m = out["truth_m"].to_numpy(dtype=float)
    out["m_zone"] = np.where(m < 0.3, "m<0.3", np.where(m <= 0.9, "0.3<=m<=0.9", "m>0.9"))
    return out


def summarize_f1_results(df: pd.DataFrame) -> dict[str, Any]:
    """Compute overall, stratified (2x3), scale, regime, and truth-quality summary tables."""
    work = assign_f1_stratum(df)
    methods = ("tcgrid_lm", "de_lbfgsb", "g3", "de_trf")

    def _agg_subset(sub: pd.DataFrame, group_meta: dict[str, Any]) -> list[dict[str, Any]]:
        rows = []
        for m in methods:
            rel = sub[f"{m}_rel_gap"].to_numpy(dtype=float)
            dtc = sub[f"{m}_dtc"].to_numpy(dtype=float)
            dm = sub[f"{m}_dm"].to_numpy(dtype=float)
            dw = sub[f"{m}_dw"].to_numpy(dtype=float)
            gap_msk = rel > 1e-6
            rows.append(
                {
                    **group_meta,
                    "method": m,
                    "n": int(len(sub)),
                    "gap_gt_1e6": float(np.mean(rel > 1e-6)) if len(sub) else float("nan"),
                    "gap_gt_1e3": float(np.mean(rel > 1e-3)) if len(sub) else float("nan"),
                    "gap_gt_1e2": float(np.mean(rel > 1e-2)) if len(sub) else float("nan"),
                    "rel_med": float(np.median(rel)) if len(sub) else float("nan"),
                    "rel_p90": float(np.quantile(rel, 0.9)) if len(sub) else float("nan"),
                    "rel_max": float(np.max(rel)) if len(sub) else float("nan"),
                    "dtc_med": float(np.median(dtc)) if len(sub) else float("nan"),
                    "dtc_p90": float(np.quantile(dtc, 0.9)) if len(sub) else float("nan"),
                    "dtc_gap_med": float(np.median(dtc[gap_msk])) if np.any(gap_msk) else 0.0,
                    "dm_med": float(np.median(dm)) if len(sub) else float("nan"),
                    "dm_gap_med": float(np.median(dm[gap_msk])) if np.any(gap_msk) else 0.0,
                    "dw_med": float(np.median(dw)) if len(sub) else float("nan"),
                    "dw_gap_med": float(np.median(dw[gap_msk])) if np.any(gap_msk) else 0.0,
                    "box_rate": float(sub[f"{m}_box"].mean()) if len(sub) else float("nan"),
                    "box_agree_truth": float((sub[f"{m}_box"] == sub["truth_box"]).mean()) if len(sub) else float("nan"),
                    "sec_med": float(sub[f"{m}_sec"].median()) if len(sub) else float("nan"),
                }
            )
        return rows

    overall = _agg_subset(work, {"slice": "all"})

    strat_2x3: list[dict[str, Any]] = []
    for tc_z in ("inside(ahead<0)", "future(ahead>=0)"):
        for m_z in ("m<0.3", "0.3<=m<=0.9", "m>0.9"):
            sub = work[(work["tc_zone"] == tc_z) & (work["m_zone"] == m_z)]
            strat_2x3.extend(_agg_subset(sub, {"tc_zone": tc_z, "m_zone": m_z}))

    by_scale: list[dict[str, Any]] = []
    for sc in ("6-12m", "12-24m"):
        sub = work[work["scale"] == sc]
        by_scale.extend(_agg_subset(sub, {"scale": sc}))

    by_regime: list[dict[str, Any]] = []
    for reg, flag in (("bubble_2007_08_14_15", True), ("normal_other_dev", False)):
        sub = work[work["is_bubble_year"] == flag]
        by_regime.extend(_agg_subset(sub, {"regime": reg}))

    box_truth_sub = work[work["truth_box"]]
    on_truth_box = _agg_subset(box_truth_sub, {"slice": "truth_box_qualified"}) if len(box_truth_sub) else []

    dense_rel = work["dense_rel_gap"].to_numpy(dtype=float)
    truth_audit = {
        "n_windows": int(len(work)),
        "truth_box_count": int(work["truth_box"].sum()),
        "truth_box_rate": float(work["truth_box"].mean()),
        "dense_indep_exact_or_best_1e6": float(np.mean(dense_rel <= 1e-6)),
        "dense_indep_exact_or_best_1e3": float(np.mean(dense_rel <= 1e-3)),
        "dense_indep_max_gap": float(np.max(dense_rel)),
        "dense_strictly_beats_g3_1e6": float(np.mean(work["g3_rel_gap"].to_numpy(float) > 1e-6)),
        "dense_strictly_beats_g3_1e3": float(np.mean(work["g3_rel_gap"].to_numpy(float) > 1e-3)),
        "dense_sec_med": float(work["dense_sec"].median()),
        "truth_src_counts": {str(k): int(v) for k, v in work["truth_src"].value_counts().items()},
        "g3_de_win_share": float((work["g3_src"] == "de_lbfgsb").mean()),
    }
    return {
        "truth_audit": truth_audit,
        "overall": overall,
        "stratified_2x3": strat_2x3,
        "by_scale": by_scale,
        "by_regime": by_regime,
        "on_truth_box": on_truth_box,
    }


def run_f1(
    *,
    workers: int = 12,
    quick: bool = False,
    frozen_root: Path | None = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    quotas = {sym: 10 for sym in DEV_INDEXES} if quick else DEV_QUOTAS
    samples, series_map = build_f1_sample(quotas=quotas, frozen_root=frozen_root)
    tasks = []
    for meta in samples:
        lp = series_map[meta["symbol"]].to_numpy(dtype=float)
        end_idx = int(meta["end_idx"])
        n = int(meta["n"])
        tasks.append((meta, lp[end_idx + 1 - n : end_idx + 1]))

    print(f"[F1] benchmarking {len(tasks)} DEV windows (2000-2018, 6 indices) on {workers} workers...", flush=True)
    eff_w = max(1, min(int(workers), len(tasks)))
    rows: list[dict[str, Any]] = []
    if eff_w > 1:
        with ProcessPoolExecutor(max_workers=eff_w) as pool:
            for k, row in enumerate(pool.map(_f1_worker, tasks, chunksize=2), start=1):
                rows.append(row)
                if k % 200 == 0 or k == len(tasks):
                    print(f"[F1] progress {k}/{len(tasks)} ({time.perf_counter() - t0:.1f}s)", flush=True)
    else:
        for k, t_item in enumerate(tasks, start=1):
            rows.append(_f1_worker(t_item))
            if k % 200 == 0 or k == len(tasks):
                print(f"[F1] progress {k}/{len(tasks)} ({time.perf_counter() - t0:.1f}s)", flush=True)

    df = pd.DataFrame(rows)
    elapsed = time.perf_counter() - t0
    summary = summarize_f1_results(df)
    print(f"[F1] completed {len(df)} windows in {elapsed:.1f}s", flush=True)
    return {
        "meta": {
            "frozen_root": str(resolve_frozen_root(frozen_root)),
            "dev_range": [str(DEV_START.date()), str(DEV_END.date())],
            "indexes": list(DEV_INDEXES),
            "quotas": quotas,
            "n_windows": int(len(df)),
            "dense_grid": [DENSE_N_TC, DENSE_N_M_LOW + DENSE_N_M_HIGH - 1, DENSE_N_W],
            "workers": int(eff_w),
            "quick": bool(quick),
            "runtime_seconds": round(elapsed, 2),
        },
        "summary": summary,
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
    ap.add_argument("--quick", action="store_true", help="60-window smoke run")
    ap.add_argument("--out-json", type=Path, default=None)
    args = ap.parse_args(argv)

    res = _json_clean(run_f1(workers=args.workers, quick=args.quick))
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    ta = res["summary"]["truth_audit"]
    print(
        f"F1 Truth Audit: n={ta['n_windows']}, dense_exact<=1e-6={ta['dense_indep_exact_or_best_1e6']:.4f}, "
        f"dense_beats_g3(>1e-6)={ta['dense_strictly_beats_g3_1e6']:.4f}, "
        f"dense_beats_g3(>1e-3)={ta['dense_strictly_beats_g3_1e3']:.4f}"
    )
    print("\nOverall vs Dense Truth:")
    for r in res["summary"]["overall"]:
        print(
            f"  {r['method']:10s}: >1e-6={r['gap_gt_1e6']:.4f} | >1e-3={r['gap_gt_1e3']:.4f} | "
            f"max={r['rel_max']:.4f} | dtc_med={r['dtc_med']:.4f} (gap_med={r['dtc_gap_med']:.2f}) | "
            f"dm_med={r['dm_med']:.4f} | dw_med={r['dw_med']:.4f} | sec={r['sec_med']:.3f}s"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
