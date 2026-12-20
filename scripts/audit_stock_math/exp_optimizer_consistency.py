"""Stage 3A: 3-Optimizer Consistency Audit (tcgrid_lm vs g3 vs de_trf) & F2 t_c Profile Identifiability.

Resolves the open optimizer-parity debt in ``docs/lppls_spec.md`` and benchmarks
F2 ``t_c`` profile identifiability from ``docs/plan_lppls_fit_accuracy.md`` §1 F2.

Fully offline, deterministic, and independent of ``exchange_calendars``: reads
frozen A-share index parquets directly from ``data/frozen/v20261104/`` (fallback
``v20261024``) and uses ``research.lppls.core``, ``research.optim.optimizers``,
``research.features.lppls_rules``, ``research.labels.top``, and
``research.synth.{lppls_synth,nulls}``.

Usage:
    PYTHONPATH=. python scripts/audit_stock_math/exp_optimizer_consistency.py \
        --workers 16 --out-json /path/to/summary.json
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

# Prevent BLAS oversubscription when running multiprocessing workers.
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
from scipy.stats import spearmanr  # noqa: E402

from research.features.lppls_rules import SCALES_FCO, _derived, grid_rules, rules  # noqa: E402
from research.labels.top import consensus_tops, epsilon_tops, event_segments, label_top  # noqa: E402
from research.lppls import core  # noqa: E402
from research.optim.optimizers import de_lbfgsb, de_trf, grid_profile, tcgrid_lm  # noqa: E402
from research.synth.lppls_synth import sample as sample_lppls  # noqa: E402
from research.synth.nulls import sample_null  # noqa: E402

# ---------------------------------------------------------------------------
# Protocol Constants (matching docs/optimizer_consistency_spec.md)
# ---------------------------------------------------------------------------

FROZEN_CANDIDATES = (
    ROOT / "data" / "frozen" / "v20261104",
    ROOT / "data" / "frozen" / "v20261024",
)

AUDIT_SYMBOLS: tuple[str, ...] = ("sh000001", "sh000300", "sz399006")

# 11 windows in 6-12m (127-252) + 11 windows in 12-24m (253-504) = 22 windows/date.
# Equal granularity (1/11 = 9.09%) cleanly separates q=0.05 (>=1), 0.10 (>=2), 0.20 (>=3).
SCALE_6_12M_WINDOWS: tuple[int, ...] = tuple(range(130, 251, 12))
SCALE_12_24M_WINDOWS: tuple[int, ...] = tuple(range(260, 501, 24))
AUDIT_WINDOWS: tuple[int, ...] = SCALE_6_12M_WINDOWS + SCALE_12_24M_WINDOWS

BUBBLE_2007_DATES: tuple[str, ...] = (
    "2007-06-15",
    "2007-07-16",
    "2007-09-14",
    "2007-10-15",
)
BUBBLE_2015_DATES: tuple[str, ...] = (
    "2015-02-13",
    "2015-04-15",
    "2015-05-15",
    "2015-06-05",
)
NORMAL_2019_2024_DATES: tuple[str, ...] = tuple(
    f"{year}-{md}"
    for year in range(2019, 2025)
    for md in ("02-15", "08-15")
)

ALARM_THRESHOLDS: tuple[float, ...] = (0.05, 0.10, 0.20)
F2_C_GRID: tuple[float, ...] = (0.01, 0.02, 0.03, 0.05, 0.08, 0.10, 0.15)
F2_WIDTH_THRESHOLDS: tuple[float, ...] = (30.0, 45.0, 60.0, 90.0)
F2_M_BOUNDS_BOX: tuple[float, float] = (0.1, 0.9)
F2_W_BOUNDS_BOX: tuple[float, float] = (6.0, 13.0)
F2_TC_EXT_FRAC: tuple[float, float] = (-0.2, 0.6)
F2_TC_FUT_FRAC: tuple[float, float] = (0.0, 0.6)  # lower bound clamped to dt + 0.5

PARITY_GATE = {
    "max_sse_worse_1e3": 0.02,
    "min_pearson_r": 0.95,
    "max_conf_mae": 0.025,
    "min_jaccard_q05": 0.80,
    "min_jaccard_median": 0.80,
}

SYNTH_SCENARIOS: tuple[dict[str, Any], ...] = (
    {"scenario": "lppls_ar1_s001", "kind": "bubble", "noise": "ar1", "sigma": 0.01},
    {"scenario": "lppls_ar1_s002", "kind": "bubble", "noise": "ar1", "sigma": 0.02},
    {"scenario": "lppls_garch_s002", "kind": "bubble", "noise": "garch", "sigma": 0.02},
    {"scenario": "null_gbm_drift", "kind": "null", "null_kind": "gbm", "sigma": 0.02, "drift": 0.004},
    {"scenario": "null_power_only", "kind": "null", "null_kind": "power_only", "sigma": 0.01, "drift": 0.0},
    {"scenario": "null_gbm0", "kind": "null", "null_kind": "gbm", "sigma": 0.02, "drift": 0.0},
)


# ---------------------------------------------------------------------------
# Frozen Data & Sample Grid Helpers (strict PIT, no exchange_calendars)
# ---------------------------------------------------------------------------

def resolve_frozen_root(frozen_root: Path | None = None) -> Path:
    if frozen_root is not None:
        return Path(frozen_root)
    for cand in FROZEN_CANDIDATES:
        if cand.exists():
            return cand
    raise FileNotFoundError(f"No frozen data directory found among {FROZEN_CANDIDATES}")


def load_frozen_logp(symbol: str, frozen_root: Path | None = None) -> pd.Series:
    root = resolve_frozen_root(frozen_root)
    path = root / f"{symbol}_qfq.parquet"
    if not path.exists():
        raise FileNotFoundError(f"Frozen parquet not found: {path}")
    df = pd.read_parquet(path)
    df = df.assign(date=pd.to_datetime(df["date"])).sort_values("date").drop_duplicates("date", keep="last")
    close = df["close"].to_numpy(dtype=float)
    if np.any(close <= 0):
        raise ValueError(f"Non-positive close price in {path}")
    return pd.Series(np.log(close), index=pd.DatetimeIndex(df["date"]), name=symbol)


def resolve_trading_date(index: pd.DatetimeIndex, target: str) -> pd.Timestamp:
    """Return latest trading day <= target (strict PIT; never looks ahead)."""
    ts = pd.Timestamp(target)
    pos = int(index.searchsorted(ts, side="right")) - 1
    if pos < 0:
        raise ValueError(f"Target date {target} precedes series start {index[0].date()}")
    return pd.Timestamp(index[pos])


def compute_top_event_dates(logp: pd.Series) -> pd.DatetimeIndex:
    """Recompute official research.labels.top consensus top event end+1 dates."""
    lp = logp.to_numpy(dtype=float)
    cal = logp.index
    hits = epsilon_tops(lp)
    tops = consensus_tops(lp, hits, share=0.5)
    lab = label_top(cal, lp, tops)
    out = []
    for _, end in event_segments(lab["y"]):
        idx = int(cal.get_indexer([end])[0])
        if 0 <= idx + 1 < len(cal):
            out.append(cal[idx + 1])
    return pd.DatetimeIndex(out)


def scale_for_window(n: int) -> str:
    for sc in ("6-12m", "12-24m"):
        lo, hi = SCALES_FCO[sc]
        if lo <= n <= hi:
            return sc
    return "other"


def build_sample_grid(
    symbols: tuple[str, ...] = AUDIT_SYMBOLS,
    *,
    frozen_root: Path | None = None,
    quick: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, pd.Series]]:
    """Build deterministic stratified (symbol, asof_date) grid with forward labels."""
    series_map = {sym: load_frozen_logp(sym, frozen_root=frozen_root) for sym in symbols}
    top_pos_map: dict[str, np.ndarray] = {}
    for sym, logp in series_map.items():
        tdates = compute_top_event_dates(logp)
        top_pos_map[sym] = np.sort(logp.index.get_indexer(tdates))

    b07 = BUBBLE_2007_DATES[::2] if quick else BUBBLE_2007_DATES
    b15 = BUBBLE_2015_DATES[::2] if quick else BUBBLE_2015_DATES
    norm = NORMAL_2019_2024_DATES[::3] if quick else NORMAL_2019_2024_DATES

    grid: list[dict[str, Any]] = []
    for sym in symbols:
        logp = series_map[sym]
        cal = logp.index
        lp = logp.to_numpy(dtype=float)
        tpos = top_pos_map[sym]
        specs: list[tuple[str, tuple[str, ...]]] = []
        if sym in ("sh000001", "sh000300"):
            specs.append(("bubble_2007", b07))
        specs.append(("bubble_2015", b15))
        specs.append(("normal_2019_2024", norm))

        seen_dates: set[pd.Timestamp] = set()
        for regime, targets in specs:
            for target in targets:
                actual = resolve_trading_date(cal, target)
                if actual in seen_dates:
                    continue
                seen_dates.add(actual)
                end_idx = int(cal.get_indexer([actual])[0])
                if end_idx + 1 < max(AUDIT_WINDOWS):
                    continue
                # Forward 120-trading-day evaluation (ex-post scoring only, never fed into fits).
                nxt_i = int(np.searchsorted(tpos, end_idx, side="right"))
                hit_top_120 = bool(nxt_i < len(tpos) and (tpos[nxt_i] - end_idx) <= 120)
                fwd_seg = lp[end_idx + 1 : end_idx + 121]
                dd_120 = float(1.0 - np.exp(fwd_seg.min() - lp[end_idx])) if len(fwd_seg) == 120 else float("nan")
                grid.append(
                    {
                        "symbol": sym,
                        "target_date": target,
                        "date": str(actual.date()),
                        "end_idx": end_idx,
                        "regime": regime,
                        "is_bubble_regime": regime.startswith("bubble_"),
                        "hit_top_120": hit_top_120,
                        "dd_120": dd_120,
                    }
                )
    return grid, series_map


# ---------------------------------------------------------------------------
# LPPLS v2 Bounds & Optimizer Comparison Helpers
# ---------------------------------------------------------------------------

def v2_bounds(n: int) -> tuple[np.ndarray, np.ndarray]:
    """Exact LPPLS_BOX=v2 search bounds for window length n (ALLOW_INSIDE=True)."""
    if n < 5:
        raise ValueError(f"Window length n must be >= 5, got {n}")
    dt = float(n - 1)
    lo = np.array([dt - 0.2 * dt, 0.01, 1.0], dtype=float)
    hi = np.array([dt + 0.2 * dt, 2.0, 50.0], dtype=float)
    return lo, hi


def _row_from_fit(
    y: np.ndarray,
    theta: np.ndarray,
    *,
    optimizer: str,
    seconds: float,
    nfev: int,
    g3_src: str = "",
) -> dict[str, Any]:
    n = len(y)
    t = np.arange(n, dtype=float)
    tc, m, w = float(theta[0]), float(theta[1]), float(theta[2])
    sse_val, beta = core.lin_fit(t, y, tc, m, w)
    if beta is None or not np.isfinite(sse_val):
        raise RuntimeError(f"Infeasible fit for optimizer={optimizer}: theta={theta}")
    A, B, C1, C2 = map(float, beta)
    sst = float(((y - y.mean()) ** 2).sum())
    r2 = 1.0 - float(sse_val) / sst if sst > 0 else float("nan")
    return {
        "optimizer": optimizer,
        "n": int(n),
        "scale": scale_for_window(int(n)),
        "tc": tc,
        "m": m,
        "w": w,
        "A": A,
        "B": B,
        "C1": C1,
        "C2": C2,
        "sse": float(sse_val),
        "r2": float(r2),
        "y_std": float(np.std(y)),
        "seconds": float(seconds),
        "nfev": int(nfev),
        "g3_src": g3_src,
        # Dummy power-law columns required by lppls_rules.rules() schema.
        "pow_tc": tc,
        "pow_m": m,
        "pow_B": B,
        "pow_sse": float(sse_val),
    }


def enrich_rules(df: pd.DataFrame) -> pd.DataFrame:
    """Attach canonical derived quantities and box / g_fco_standard flags via lppls_rules."""
    if df.empty:
        return df.copy()
    work = df.reset_index(drop=True).copy()
    if "date" not in work.columns:
        work["date"] = pd.Timestamp("2000-01-01")
    d = _derived(work)
    r = rules(d)
    gr = grid_rules(d)
    d["box"] = r["box"].astype(bool)
    d["g_fco_standard"] = gr["g_fco_standard"].astype(bool)
    return d


def fit_window_optimizers(
    y: np.ndarray,
    *,
    seed: int = 0,
    n_random: int = 10,
    warm_starts_de_trf: list[tuple[float, float, float]] | None = None,
    include_cold: bool = True,
) -> dict[str, dict[str, Any]]:
    """Run tcgrid_lm, g3, de_trf (and optionally de_trf_cold) on one window under v2."""
    prev_inside = core.ALLOW_INSIDE
    core.ALLOW_INSIDE = True
    try:
        y_arr = np.asarray(y, dtype=float)
        n = len(y_arr)
        t = np.arange(n, dtype=float)
        lo, hi = v2_bounds(n)

        r_tc = tcgrid_lm(t, y_arr, lo, hi, seed=seed, n_random=n_random)
        r_de = de_lbfgsb(t, y_arr, lo, hi, seed=seed)
        if r_de.sse < r_tc.sse:
            g3_theta, g3_src = r_de.theta, "de_lbfgsb"
        else:
            g3_theta, g3_src = r_tc.theta, "tcgrid_lm"
        g3_sec = r_tc.seconds + r_de.seconds
        g3_nfev = r_tc.nfev + r_de.nfev

        r_trf = de_trf(t, y_arr, lo, hi, seed=seed, warm_starts=warm_starts_de_trf)

        out = {
            "tcgrid_lm": _row_from_fit(y_arr, r_tc.theta, optimizer="tcgrid_lm", seconds=r_tc.seconds, nfev=r_tc.nfev),
            "g3": _row_from_fit(y_arr, g3_theta, optimizer="g3", seconds=g3_sec, nfev=g3_nfev, g3_src=g3_src),
            "de_trf": _row_from_fit(y_arr, r_trf.theta, optimizer="de_trf", seconds=r_trf.seconds, nfev=r_trf.nfev),
        }
        if include_cold:
            if warm_starts_de_trf:
                r_cold = de_trf(t, y_arr, lo, hi, seed=seed, warm_starts=None)
            else:
                r_cold = r_trf
            out["de_trf_cold"] = _row_from_fit(
                y_arr, r_cold.theta, optimizer="de_trf_cold", seconds=r_cold.seconds, nfev=r_cold.nfev
            )
        return out
    finally:
        core.ALLOW_INSIDE = prev_inside


def fit_asof_optimizers(
    y_full: np.ndarray,
    end_idx: int,
    windows: tuple[int, ...] = AUDIT_WINDOWS,
    *,
    seed: int = 0,
    n_random: int = 10,
    include_cold: bool = True,
) -> list[dict[str, Any]]:
    """Fit all windows for a single as-of date, preserving daily.py's de_trf warm-start chain."""
    rows: list[dict[str, Any]] = []
    prev_n: int | None = None
    prev_theta: tuple[float, float, float] | None = None
    for n in sorted(windows):
        if end_idx + 1 < n:
            continue
        seg = np.asarray(y_full[end_idx + 1 - n : end_idx + 1], dtype=float)
        warm_starts = None
        if prev_theta is not None and prev_n is not None:
            prev_ahead = prev_theta[0] - (prev_n - 1)
            warm_starts = [(float(n - 1 + prev_ahead), prev_theta[1], prev_theta[2])]
        res = fit_window_optimizers(
            seg,
            seed=seed,
            n_random=n_random,
            warm_starts_de_trf=warm_starts,
            include_cold=include_cold,
        )
        trf_row = res["de_trf"]
        prev_n = int(n)
        prev_theta = (float(trf_row["tc"]), float(trf_row["m"]), float(trf_row["w"]))
        rows.extend(res.values())
    return rows


def _opt_worker(task: tuple[dict[str, Any], np.ndarray, tuple[int, ...], int, bool]) -> list[dict[str, Any]]:
    meta, y_slice, windows, n_random, include_cold = task
    end_idx = len(y_slice) - 1
    rows = fit_asof_optimizers(y_slice, end_idx, windows, seed=0, n_random=n_random, include_cold=include_cold)
    for row in rows:
        row["symbol"] = meta["symbol"]
        row["date"] = meta["date"]
        row["regime"] = meta["regime"]
        row["is_bubble_regime"] = meta["is_bubble_regime"]
        row["hit_top_120"] = meta["hit_top_120"]
        row["dd_120"] = meta["dd_120"]
    return rows


def _jaccard(mask_a: np.ndarray, mask_b: np.ndarray) -> float:
    a = np.asarray(mask_a, dtype=bool)
    b = np.asarray(mask_b, dtype=bool)
    union = int(np.sum(a | b))
    if union == 0:
        return float("nan")
    return float(np.sum(a & b) / union)


def compare_optimizer_pair(df: pd.DataFrame, opt_a: str, opt_b: str) -> dict[str, Any]:
    """Pairwise window-level SSE, parameter, and rule-agreement metrics (A relative to B)."""
    keys = ["symbol", "date", "n"]
    a = df[df["optimizer"] == opt_a].set_index(keys)
    b = df[df["optimizer"] == opt_b].set_index(keys)
    common = a.index.intersection(b.index)
    a = a.loc[common]
    b = b.loc[common]
    n_win = len(common)
    if n_win == 0:
        raise ValueError(f"No matched windows for {opt_a} vs {opt_b}")

    rel = (a["sse"].to_numpy(float) - b["sse"].to_numpy(float)) / np.maximum(b["sse"].to_numpy(float), 1e-12)
    dtc = np.abs(a["tc"].to_numpy(float) - b["tc"].to_numpy(float))
    dm = np.abs(a["m"].to_numpy(float) - b["m"].to_numpy(float))
    dw = np.abs(a["w"].to_numpy(float) - b["w"].to_numpy(float))

    gap_mask = np.abs(rel) > 1e-6
    box_a = a["box"].to_numpy(bool)
    box_b = b["box"].to_numpy(bool)
    box_any = box_a | box_b
    std_a = a["g_fco_standard"].to_numpy(bool)
    std_b = b["g_fco_standard"].to_numpy(bool)

    def _q(arr: np.ndarray, q: float) -> float:
        return float(np.quantile(arr, q)) if len(arr) else float("nan")

    return {
        "pair": f"{opt_a}_vs_{opt_b}",
        "opt_a": opt_a,
        "opt_b": opt_b,
        "n_windows": int(n_win),
        "frac_gap_gt_1e6": float(np.mean(np.abs(rel) > 1e-6)),
        "frac_gap_gt_1e3": float(np.mean(np.abs(rel) > 1e-3)),
        "frac_a_better_1e6": float(np.mean(rel < -1e-6)),
        "frac_a_better_1e3": float(np.mean(rel < -1e-3)),
        "frac_a_worse_1e6": float(np.mean(rel > 1e-6)),
        "frac_a_worse_1e3": float(np.mean(rel > 1e-3)),
        "rel_sse_median": _q(rel, 0.5),
        "rel_sse_p10": _q(rel, 0.1),
        "rel_sse_p90": _q(rel, 0.9),
        "rel_sse_min": float(np.min(rel)),
        "rel_sse_max": float(np.max(rel)),
        "dtc_median": _q(dtc, 0.5),
        "dtc_p90": _q(dtc, 0.9),
        "dm_median": _q(dm, 0.5),
        "dm_p90": _q(dm, 0.9),
        "dw_median": _q(dw, 0.5),
        "dw_p90": _q(dw, 0.9),
        "dtc_gap_median": _q(dtc[gap_mask], 0.5),
        "dtc_gap_p90": _q(dtc[gap_mask], 0.9),
        "dtc_box_median": _q(dtc[box_any], 0.5),
        "dtc_box_p90": _q(dtc[box_any], 0.9),
        "box_rate_a": float(np.mean(box_a)),
        "box_rate_b": float(np.mean(box_b)),
        "box_window_jaccard": _jaccard(box_a, box_b),
        "box_exact_agree": float(np.mean(box_a == box_b)),
        "std_rate_a": float(np.mean(std_a)),
        "std_rate_b": float(np.mean(std_b)),
        "std_window_jaccard": _jaccard(std_a, std_b),
        "std_exact_agree": float(np.mean(std_a == std_b)),
        "sec_median_a": float(a["seconds"].median()),
        "sec_median_b": float(b["seconds"].median()),
    }


def stratified_sse_gap(df: pd.DataFrame, opt_a: str, opt_b: str, ref_opt: str = "g3") -> list[dict[str, Any]]:
    """Stratify SSE gap of opt_a vs opt_b by reference (inside/future t_c × low/mid-high m)."""
    keys = ["symbol", "date", "n"]
    a = df[df["optimizer"] == opt_a].set_index(keys)
    b = df[df["optimizer"] == opt_b].set_index(keys)
    ref = df[df["optimizer"] == ref_opt].set_index(keys)
    common = a.index.intersection(b.index).intersection(ref.index)
    a, b, ref = a.loc[common], b.loc[common], ref.loc[common]
    rel = (a["sse"].to_numpy(float) - b["sse"].to_numpy(float)) / np.maximum(b["sse"].to_numpy(float), 1e-12)
    ahead_ref = ref["ahead"].to_numpy(float)
    m_ref = ref["m"].to_numpy(float)
    rows = []
    for tc_zone, tc_mask in (("inside(ahead<0)", ahead_ref < 0), ("future(ahead>=0)", ahead_ref >= 0)):
        for m_zone, m_mask in (("low_m(<0.3)", m_ref < 0.3), ("mid_hi_m(>=0.3)", m_ref >= 0.3)):
            msk = tc_mask & m_mask
            sub = rel[msk]
            rows.append(
                {
                    "pair": f"{opt_a}_vs_{opt_b}",
                    "tc_zone": tc_zone,
                    "m_zone": m_zone,
                    "n": int(np.sum(msk)),
                    "frac_a_worse_1e6": float(np.mean(sub > 1e-6)) if len(sub) else float("nan"),
                    "frac_a_worse_1e3": float(np.mean(sub > 1e-3)) if len(sub) else float("nan"),
                    "frac_a_better_1e6": float(np.mean(sub < -1e-6)) if len(sub) else float("nan"),
                    "rel_sse_median": float(np.median(sub)) if len(sub) else float("nan"),
                    "rel_sse_p90": float(np.quantile(sub, 0.9)) if len(sub) else float("nan"),
                }
            )
    return rows


def compute_scale_confidence(df: pd.DataFrame) -> pd.DataFrame:
    """Aggregate window rule passes into scale-level confidence per (optimizer, symbol, date, scale)."""
    sub = df[df["scale"].isin(("6-12m", "12-24m"))].copy()
    grouped = (
        sub.groupby(["optimizer", "symbol", "date", "regime", "scale"], as_index=False)
        .agg(
            n_windows=("n", "size"),
            box_conf=("box", "mean"),
            g_fco_standard_conf=("g_fco_standard", "mean"),
            is_bubble_regime=("is_bubble_regime", "first"),
            hit_top_120=("hit_top_120", "first"),
            dd_120=("dd_120", "first"),
        )
    )
    return grouped


def _safe_pearson(x: np.ndarray, y: np.ndarray) -> float:
    if len(x) < 2 or np.std(x) == 0.0 or np.std(y) == 0.0:
        return 1.0 if np.allclose(x, y) else float("nan")
    return float(np.corrcoef(x, y)[0, 1])


def _safe_spearman(x: np.ndarray, y: np.ndarray) -> float:
    if len(x) < 2 or np.std(x) == 0.0 or np.std(y) == 0.0:
        return 1.0 if np.allclose(x, y) else float("nan")
    res = spearmanr(x, y)
    return float(res.statistic)


def compare_scale_confidence(
    conf_df: pd.DataFrame,
    opt_a: str,
    opt_b: str,
    *,
    thresholds: tuple[float, ...] = ALARM_THRESHOLDS,
) -> list[dict[str, Any]]:
    """Compare scale-level confidence correlation, MAE, and alarm Jaccard overlap."""
    rows: list[dict[str, Any]] = []
    for scale in ("6-12m", "12-24m"):
        a = conf_df[(conf_df["optimizer"] == opt_a) & (conf_df["scale"] == scale)].set_index(["symbol", "date"])
        b = conf_df[(conf_df["optimizer"] == opt_b) & (conf_df["scale"] == scale)].set_index(["symbol", "date"])
        common = a.index.intersection(b.index)
        a, b = a.loc[common], b.loc[common]
        for rule_name, col in (("box", "box_conf"), ("g_fco_standard", "g_fco_standard_conf")):
            xa = a[col].to_numpy(dtype=float)
            xb = b[col].to_numpy(dtype=float)
            diff = xa - xb
            row: dict[str, Any] = {
                "pair": f"{opt_a}_vs_{opt_b}",
                "opt_a": opt_a,
                "opt_b": opt_b,
                "scale": scale,
                "rule": rule_name,
                "n_obs": int(len(common)),
                "pearson_r": _safe_pearson(xa, xb),
                "spearman_rho": _safe_spearman(xa, xb),
                "mae": float(np.mean(np.abs(diff))),
                "rmse": float(np.sqrt(np.mean(diff**2))),
                "max_abs_diff": float(np.max(np.abs(diff))),
                "mean_bias": float(np.mean(diff)),
            }
            jacs = []
            for q in thresholds:
                al_a = xa >= q
                al_b = xb >= q
                j = _jaccard(al_a, al_b)
                tag = f"q{int(round(q * 100)):02d}"
                row[f"jaccard_{tag}"] = j
                row[f"n_alarm_a_{tag}"] = int(np.sum(al_a))
                row[f"n_alarm_b_{tag}"] = int(np.sum(al_b))
                if np.isfinite(j):
                    jacs.append(j)
            row["jaccard_median"] = float(np.median(jacs)) if jacs else float("nan")
            rows.append(row)
    return rows


def evaluate_parity_gate(pair_summary: dict[str, Any], scale_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Evaluate pre-specified parity gate from docs/optimizer_consistency_spec.md §2.2."""
    sse_worse = pair_summary["frac_a_worse_1e3"]
    min_r = min(r["pearson_r"] for r in scale_rows if np.isfinite(r["pearson_r"]))
    max_mae = max(r["mae"] for r in scale_rows)
    q05_jacs = [r["jaccard_q05"] for r in scale_rows if np.isfinite(r["jaccard_q05"])]
    all_jacs = [
        r[f"jaccard_q{int(round(q * 100)):02d}"]
        for r in scale_rows
        for q in ALARM_THRESHOLDS
        if np.isfinite(r[f"jaccard_q{int(round(q * 100)):02d}"])
    ]
    min_q05 = min(q05_jacs) if q05_jacs else float("nan")
    med_jac = float(np.median(all_jacs)) if all_jacs else float("nan")

    checks = {
        "sse_worse_1e3_ok": bool(sse_worse <= PARITY_GATE["max_sse_worse_1e3"]),
        "pearson_r_ok": bool(min_r >= PARITY_GATE["min_pearson_r"]),
        "conf_mae_ok": bool(max_mae <= PARITY_GATE["max_conf_mae"]),
        "jaccard_q05_ok": bool(np.isfinite(min_q05) and min_q05 >= PARITY_GATE["min_jaccard_q05"]),
        "jaccard_med_ok": bool(np.isfinite(med_jac) and med_jac >= PARITY_GATE["min_jaccard_median"]),
    }
    return {
        "pair": pair_summary["pair"],
        "pass": all(checks.values()),
        "sse_worse_1e3": float(sse_worse),
        "min_pearson_r": float(min_r),
        "max_conf_mae": float(max_mae),
        "min_jaccard_q05": float(min_q05),
        "median_jaccard_all": float(med_jac),
        "checks": checks,
    }


# ---------------------------------------------------------------------------
# Experiment 2: F2 t_c Profile Identifiability
# ---------------------------------------------------------------------------

def extract_contiguous_interval(
    tcs: np.ndarray,
    prof_sse: np.ndarray,
    c: float,
    *,
    anchor_idx: int | None = None,
    sse_ref: float | None = None,
) -> dict[str, Any]:
    """Find contiguous t_c interval around minimum/anchor with SSE(t_c) <= SSE_min*(1+c).

    Uses linear interpolation at the first grid crossing outside the accepted
    contiguous region (never extrapolating past the profile grid endpoints).
    """
    tcs_arr = np.asarray(tcs, dtype=float)
    prof_arr = np.asarray(prof_sse, dtype=float)
    if len(tcs_arr) != len(prof_arr) or len(tcs_arr) == 0:
        raise ValueError("tcs and prof_sse must be non-empty 1D arrays of equal length")
    if c < 0:
        raise ValueError(f"c must be >= 0, got {c}")
    if not np.all(np.diff(tcs_arr) >= 0):
        order = np.argsort(tcs_arr)
        tcs_arr = tcs_arr[order]
        prof_arr = prof_arr[order]

    finite_mask = np.isfinite(prof_arr)
    if not np.any(finite_mask):
        return {
            "tc_lo": float("nan"),
            "tc_hi": float("nan"),
            "width": float("nan"),
            "tc_min": float("nan"),
            "sse_min": float("inf"),
            "threshold": float("inf"),
            "clipped_lo": False,
            "clipped_hi": False,
            "multi_modal": False,
        }

    idx_min = int(np.nanargmin(prof_arr))
    grid_min = float(prof_arr[idx_min])
    s_min = grid_min if sse_ref is None or not np.isfinite(sse_ref) else min(grid_min, float(sse_ref))
    thr = s_min * (1.0 + float(c))

    idx = idx_min
    if anchor_idx is not None and 0 <= int(anchor_idx) < len(prof_arr):
        cand = int(anchor_idx)
        if np.isfinite(prof_arr[cand]) and prof_arr[cand] <= thr:
            idx = cand

    lo_i = idx
    while lo_i > 0 and np.isfinite(prof_arr[lo_i - 1]) and prof_arr[lo_i - 1] <= thr:
        lo_i -= 1
    hi_i = idx
    while hi_i < len(prof_arr) - 1 and np.isfinite(prof_arr[hi_i + 1]) and prof_arr[hi_i + 1] <= thr:
        hi_i += 1

    # Linear interpolation at boundary crossing where the neighboring point exceeds thr.
    clipped_lo = lo_i == 0
    if lo_i > 0 and np.isfinite(prof_arr[lo_i - 1]) and prof_arr[lo_i - 1] > prof_arr[lo_i]:
        frac = (thr - prof_arr[lo_i]) / (prof_arr[lo_i - 1] - prof_arr[lo_i])
        frac = float(np.clip(frac, 0.0, 1.0))
        tc_lo = float(tcs_arr[lo_i] - frac * (tcs_arr[lo_i] - tcs_arr[lo_i - 1]))
    else:
        tc_lo = float(tcs_arr[lo_i])

    clipped_hi = hi_i == len(prof_arr) - 1
    if hi_i < len(prof_arr) - 1 and np.isfinite(prof_arr[hi_i + 1]) and prof_arr[hi_i + 1] > prof_arr[hi_i]:
        frac = (thr - prof_arr[hi_i]) / (prof_arr[hi_i + 1] - prof_arr[hi_i])
        frac = float(np.clip(frac, 0.0, 1.0))
        tc_hi = float(tcs_arr[hi_i] + frac * (tcs_arr[hi_i + 1] - tcs_arr[hi_i]))
    else:
        tc_hi = float(tcs_arr[hi_i])

    ok_all = finite_mask & (prof_arr <= thr)
    outside = ok_all.copy()
    outside[lo_i : hi_i + 1] = False
    multi_modal = bool(np.any(outside))

    return {
        "tc_lo": tc_lo,
        "tc_hi": tc_hi,
        "width": max(0.0, tc_hi - tc_lo),
        "tc_min": float(tcs_arr[idx_min]),
        "sse_min": float(s_min),
        "threshold": float(thr),
        "clipped_lo": clipped_lo,
        "clipped_hi": clipped_hi,
        "multi_modal": multi_modal,
    }


def compute_tc_profile(
    y: np.ndarray,
    *,
    tc_bounds: tuple[float, float] | None = None,
    m_bounds: tuple[float, float] = F2_M_BOUNDS_BOX,
    w_bounds: tuple[float, float] = F2_W_BOUNDS_BOX,
    n_tc: int = 41,
    n_m: int = 12,
    n_w: int = 16,
    polish: bool = True,
    max_nfev: int = 30,
    extra_tcs: tuple[float, ...] = (),
    allow_inside: bool = True,
) -> dict[str, Any]:
    """Compute profile SSE(t_c) = min_{m,w} min_beta ||y - X(t_c,m,w) beta||^2 over a t_c grid.

    Uses batch SVD grid search followed by optional bounded 2D TRF polish at each
    fixed t_c (choosing the better of grid-best and adjacent-t_c warm start).
    """
    y_arr = np.asarray(y, dtype=float)
    n = len(y_arr)
    if n < 5:
        raise ValueError(f"Window length must be >= 5, got {n}")
    t = np.arange(n, dtype=float)
    dt = float(n - 1)
    if tc_bounds is None:
        tc_lo = dt + F2_TC_EXT_FRAC[0] * dt if allow_inside else dt + 0.5
        tc_hi = dt + F2_TC_EXT_FRAC[1] * dt
    else:
        tc_lo, tc_hi = float(tc_bounds[0]), float(tc_bounds[1])
        if not allow_inside:
            tc_lo = max(tc_lo, dt + 0.5)
    if tc_hi <= tc_lo:
        raise ValueError(f"Invalid tc_bounds: ({tc_lo}, {tc_hi})")

    base_tcs = np.linspace(tc_lo, tc_hi, int(n_tc))
    valid_extras = [float(x) for x in extra_tcs if np.isfinite(x) and tc_lo <= float(x) <= tc_hi]
    if valid_extras:
        tcs = np.unique(np.concatenate([base_tcs, np.asarray(valid_extras, dtype=float)]))
    else:
        tcs = base_tcs

    ms = np.linspace(float(m_bounds[0]), float(m_bounds[1]), int(n_m))
    ws = np.linspace(float(w_bounds[0]), float(w_bounds[1]), int(n_w))
    lo2 = np.array([float(m_bounds[0]), float(w_bounds[0])], dtype=float)
    hi2 = np.array([float(m_bounds[1]), float(w_bounds[1])], dtype=float)

    prev_inside = core.ALLOW_INSIDE
    core.ALLOW_INSIDE = bool(allow_inside)
    try:
        grid = grid_profile(t, y_arr, tcs, ms, ws)  # (len(tcs), n_m, n_w)
        prof = np.full(len(tcs), np.inf, dtype=float)
        m_opt = np.full(len(tcs), np.nan, dtype=float)
        w_opt = np.full(len(tcs), np.nan, dtype=float)

        prev_mw: np.ndarray | None = None
        for i, tc in enumerate(tcs):
            sl = grid[i]
            if not np.any(np.isfinite(sl)):
                continue
            j, l_idx = np.unravel_index(int(np.argmin(sl)), sl.shape)
            best_s = float(sl[j, l_idx])
            best_x = np.array([ms[j], ws[l_idx]], dtype=float)

            if polish:
                start_x = best_x
                if prev_mw is not None:
                    ps, _ = core.lin_fit(t, y_arr, float(tc), float(prev_mw[0]), float(prev_mw[1]))
                    if np.isfinite(ps) and ps < best_s:
                        best_s = float(ps)
                        best_x = prev_mw.copy()
                        start_x = prev_mw.copy()

                def _resid_2d(mw: np.ndarray, _tc: float = float(tc)) -> np.ndarray:
                    X = core.design(t, _tc, float(mw[0]), float(mw[1]))
                    if X is None or not np.all(np.isfinite(X)):
                        return np.full_like(y_arr, 1e3)
                    try:
                        beta, *_ = np.linalg.lstsq(X, y_arr, rcond=None)
                        res = y_arr - X @ beta
                    except np.linalg.LinAlgError:
                        return np.full_like(y_arr, 1e3)
                    if not np.all(np.isfinite(res)):
                        return np.full_like(y_arr, 1e3)
                    return res

                try:
                    r = least_squares(
                        _resid_2d,
                        np.clip(start_x, lo2, hi2),
                        bounds=(lo2, hi2),
                        method="trf",
                        x_scale="jac",
                        ftol=1e-9,
                        xtol=1e-9,
                        gtol=1e-9,
                        max_nfev=int(max_nfev),
                    )
                    s_pol = float(r.fun @ r.fun)
                    if np.isfinite(s_pol) and s_pol < best_s:
                        best_s = s_pol
                        best_x = r.x.copy()
                except Exception:  # noqa: BLE001
                    pass

            prof[i] = best_s
            m_opt[i] = float(best_x[0])
            w_opt[i] = float(best_x[1])
            prev_mw = best_x

        idx_min = int(np.nanargmin(prof)) if np.any(np.isfinite(prof)) else 0
        return {
            "tcs": tcs,
            "prof_sse": prof,
            "m_opt": m_opt,
            "w_opt": w_opt,
            "tc_min": float(tcs[idx_min]),
            "sse_min": float(prof[idx_min]),
            "dt": dt,
            "span": float(tcs[-1] - tcs[0]),
        }
    finally:
        core.ALLOW_INSIDE = prev_inside


def _f2_synth_worker(task: tuple[dict[str, Any], int, int]) -> dict[str, Any]:
    spec, seed, n = task
    scenario = spec["scenario"]
    dt = float(n - 1)
    if spec["kind"] == "bubble":
        _, y, truth = sample_lppls(n=n, sigma=spec["sigma"], noise=spec["noise"], seed=seed, horizon=(5, 60))
        tc_true = float(truth.tc)
    else:
        _, y = sample_null(spec["null_kind"], n=n, sigma=spec["sigma"], seed=seed, drift=spec["drift"])
        tc_true = float("nan")

    # Fit with g3 under v2 to record whether this series triggers box qualification.
    prev_inside = core.ALLOW_INSIDE
    core.ALLOW_INSIDE = True
    try:
        t = np.arange(n, dtype=float)
        lo, hi = v2_bounds(n)
        r_tc = tcgrid_lm(t, y, lo, hi, seed=0, n_random=10)
        r_de = de_lbfgsb(t, y, lo, hi, seed=0)
        best = r_de if r_de.sse < r_tc.sse else r_tc
        fit_row = _row_from_fit(y, best.theta, optimizer="g3", seconds=r_tc.seconds + r_de.seconds, nfev=r_tc.nfev + r_de.nfev)
        enriched = enrich_rules(pd.DataFrame([fit_row]))
        box_pass = bool(enriched["box"].iloc[0])
        tc_hat = float(best.theta[0])
        sse_hat = float(best.sse)
    finally:
        core.ALLOW_INSIDE = prev_inside

    row: dict[str, Any] = {
        "scenario": scenario,
        "kind": spec["kind"],
        "seed": int(seed),
        "n": int(n),
        "dt": dt,
        "tc_true": tc_true,
        "tc_hat": tc_hat,
        "ahead_hat": tc_hat - dt,
        "box_pass": box_pass,
        "sse_hat": sse_hat,
    }

    for mode, allow_in, tc_b in (
        ("ext", True, (dt + F2_TC_EXT_FRAC[0] * dt, dt + F2_TC_EXT_FRAC[1] * dt)),
        ("fut", False, (dt + 0.5, dt + F2_TC_FUT_FRAC[1] * dt)),
    ):
        prof = compute_tc_profile(
            y,
            tc_bounds=tc_b,
            m_bounds=F2_M_BOUNDS_BOX,
            w_bounds=F2_W_BOUNDS_BOX,
            n_tc=41,
            n_m=12,
            n_w=16,
            polish=True,
            max_nfev=30,
            extra_tcs=(tc_hat,) if (tc_b[0] <= tc_hat <= tc_b[1]) else (),
            allow_inside=allow_in,
        )
        tcs = prof["tcs"]
        psse = prof["prof_sse"]
        row[f"{mode}_tc_min"] = prof["tc_min"]
        row[f"{mode}_sse_min"] = prof["sse_min"]
        anchor_idx = int(np.argmin(np.abs(tcs - tc_hat))) if (tc_b[0] <= tc_hat <= tc_b[1]) else None
        for c in F2_C_GRID:
            iv = extract_contiguous_interval(tcs, psse, c, anchor_idx=anchor_idx if box_pass else None)
            tag = f"{mode}_c{int(round(c * 100)):02d}"
            row[f"{tag}_width"] = iv["width"]
            row[f"{tag}_wfrac"] = iv["width"] / dt
            row[f"{tag}_clipped"] = bool(iv["clipped_lo"] or iv["clipped_hi"])
            if np.isfinite(tc_true):
                row[f"{tag}_cover"] = bool(iv["tc_lo"] <= tc_true <= iv["tc_hi"])
            else:
                row[f"{tag}_cover"] = float("nan")
    return row


def summarize_f2_synthetic(synth_df: pd.DataFrame, mode: str = "ext") -> list[dict[str, Any]]:
    """Aggregate coverage and width/dt quantiles across c values for each synthetic scenario."""
    rows: list[dict[str, Any]] = []
    for scenario, grp in synth_df.groupby("scenario", sort=False):
        kind = str(grp["kind"].iloc[0])
        box_sub = grp[grp["box_pass"]]
        for c in F2_C_GRID:
            tag = f"{mode}_c{int(round(c * 100)):02d}"
            wfrac = grp[f"{tag}_wfrac"].to_numpy(float)
            width = grp[f"{tag}_width"].to_numpy(float)
            cov = grp[f"{tag}_cover"].dropna().to_numpy(float)
            wfrac_box = box_sub[f"{tag}_wfrac"].to_numpy(float)
            cov_box = box_sub[f"{tag}_cover"].dropna().to_numpy(float)
            rows.append(
                {
                    "mode": mode,
                    "scenario": scenario,
                    "kind": kind,
                    "c": float(c),
                    "n_total": int(len(grp)),
                    "n_box": int(len(box_sub)),
                    "box_rate": float(len(box_sub) / len(grp)),
                    "width_days_med": float(np.median(width)),
                    "wfrac_med": float(np.median(wfrac)),
                    "wfrac_p25": float(np.quantile(wfrac, 0.25)),
                    "wfrac_p75": float(np.quantile(wfrac, 0.75)),
                    "frac_wfrac_ge_50": float(np.mean(wfrac >= 0.50)),
                    "coverage": float(np.mean(cov)) if len(cov) else float("nan"),
                    "box_wfrac_med": float(np.median(wfrac_box)) if len(wfrac_box) else float("nan"),
                    "box_width_days_med": float(np.median(box_sub[f"{tag}_width"])) if len(box_sub) else float("nan"),
                    "box_coverage": float(np.mean(cov_box)) if len(cov_box) else float("nan"),
                }
            )
    return rows


def select_calibrated_c(
    synth_summary: list[dict[str, Any]],
    target_scenarios: tuple[str, ...] = ("lppls_ar1_s001", "lppls_ar1_s002", "lppls_garch_s002"),
) -> float:
    """Pick smallest c in F2_C_GRID achieving 80%-95% pooled coverage across target bubble scenarios."""
    sub = [r for r in synth_summary if r["scenario"] in target_scenarios]
    if not sub:
        # Fallback if caller passed a subset containing only one scenario.
        sub = [r for r in synth_summary if r.get("coverage") is not None and np.isfinite(r["coverage"])]
    by_c: dict[float, list[float]] = {}
    for r in sub:
        by_c.setdefault(float(r["c"]), []).append(float(r["coverage"]))
    in_band = [
        c for c, vals in sorted(by_c.items())
        if 0.80 <= float(np.mean(vals)) <= 0.95 and min(vals) >= 0.75
    ]
    if in_band:
        return float(in_band[0])
    in_band_relaxed = [c for c, vals in sorted(by_c.items()) if 0.80 <= float(np.mean(vals)) <= 0.95]
    if in_band_relaxed:
        return float(in_band_relaxed[0])
    # Fallback: closest to 0.875 (midpoint of [0.80, 0.95]).
    return float(min(by_c, key=lambda c: abs(float(np.mean(by_c[c])) - 0.875)))


def _f2_real_worker(task: tuple[dict[str, Any], np.ndarray]) -> dict[str, Any]:
    meta, y = task
    n = len(y)
    dt = float(n - 1)
    tc_hat = float(meta["tc"])
    out = dict(meta)
    for mode, allow_in, tc_b in (
        ("ext", True, (dt + F2_TC_EXT_FRAC[0] * dt, dt + F2_TC_EXT_FRAC[1] * dt)),
        ("fut", False, (dt + 0.5, dt + F2_TC_FUT_FRAC[1] * dt)),
    ):
        prof = compute_tc_profile(
            y,
            tc_bounds=tc_b,
            m_bounds=F2_M_BOUNDS_BOX,
            w_bounds=F2_W_BOUNDS_BOX,
            n_tc=41,
            n_m=12,
            n_w=16,
            polish=True,
            max_nfev=30,
            extra_tcs=(tc_hat,) if (tc_b[0] <= tc_hat <= tc_b[1]) else (),
            allow_inside=allow_in,
        )
        tcs = prof["tcs"]
        psse = prof["prof_sse"]
        anchor_idx = int(np.argmin(np.abs(tcs - tc_hat))) if (tc_b[0] <= tc_hat <= tc_b[1]) else None
        out[f"{mode}_tc_min"] = prof["tc_min"]
        out[f"{mode}_sse_min"] = prof["sse_min"]
        for c in F2_C_GRID:
            iv = extract_contiguous_interval(tcs, psse, c, anchor_idx=anchor_idx)
            tag = f"{mode}_c{int(round(c * 100)):02d}"
            out[f"{tag}_width"] = iv["width"]
            out[f"{tag}_wfrac"] = iv["width"] / dt
            out[f"{tag}_clipped"] = bool(iv["clipped_lo"] or iv["clipped_hi"])
            out[f"{tag}_multimodal"] = bool(iv["multi_modal"])
    return out


def summarize_f2_real(
    g3_windows: pd.DataFrame,
    f2_real_df: pd.DataFrame,
    *,
    c_star: float,
    mode: str = "ext",
    width_thresholds: tuple[float, ...] = F2_WIDTH_THRESHOLDS,
    alarm_q: float = 0.05,
) -> dict[str, Any]:
    """Compare baseline box vs box + F2(width < W) on real A-share bubble vs normal dates."""
    tag = f"{mode}_c{int(round(c_star * 100)):02d}"
    wcol = f"{tag}_width"
    wfcol = f"{tag}_wfrac"

    base = g3_windows[g3_windows["scale"].isin(("6-12m", "12-24m"))].copy()
    if not f2_real_df.empty:
        merge_cols = ["symbol", "date", "n", wcol, wfcol]
        base = base.merge(f2_real_df[merge_cols], on=["symbol", "date", "n"], how="left")
    else:
        base[wcol] = np.nan
        base[wfcol] = np.nan

    # Window-level width distribution by regime and top-hit label (among box-qualified windows).
    box_only = base[base["box"]].copy()
    win_stats = []
    for label, msk in (
        ("all_box", np.ones(len(box_only), dtype=bool)),
        ("bubble_2007_2015", box_only["is_bubble_regime"].to_numpy(bool)),
        ("normal_2019_2024", ~box_only["is_bubble_regime"].to_numpy(bool)),
        ("hit_top_120_true", box_only["hit_top_120"].to_numpy(bool)),
        ("hit_top_120_false", ~box_only["hit_top_120"].to_numpy(bool)),
    ):
        sub = box_only[msk]
        ws = sub[wcol].dropna().to_numpy(float)
        wf = sub[wfcol].dropna().to_numpy(float)
        win_stats.append(
            {
                "group": label,
                "n_box_windows": int(len(sub)),
                "width_days_p25": float(np.quantile(ws, 0.25)) if len(ws) else float("nan"),
                "width_days_med": float(np.median(ws)) if len(ws) else float("nan"),
                "width_days_p75": float(np.quantile(ws, 0.75)) if len(ws) else float("nan"),
                "wfrac_med": float(np.median(wf)) if len(wf) else float("nan"),
                "frac_lt_60d": float(np.mean(ws < 60.0)) if len(ws) else float("nan"),
                "frac_lt_025dt": float(np.mean(wf < 0.25)) if len(wf) else float("nan"),
            }
        )

    # Scale-date alarm evaluation across width thresholds.
    filter_rows: list[dict[str, Any]] = []
    variants: list[tuple[str, pd.Series]] = [("baseline_box", base["box"])]
    for w_thr in width_thresholds:
        variants.append((f"f2_lt_{int(w_thr)}d", base["box"] & (base[wcol] < float(w_thr))))
    variants.append(("f2_lt_025dt", base["box"] & (base[wfcol] < 0.25)))
    variants.append(("f2_lt_050dt", base["box"] & (base[wfcol] < 0.50)))

    for scale in ("6-12m", "12-24m"):
        sc_df = base[base["scale"] == scale]
        for vname, vmask in variants:
            tmp = sc_df.assign(pass_flag=vmask.loc[sc_df.index].to_numpy(bool))
            agg = (
                tmp.groupby(["symbol", "date"], as_index=False)
                .agg(
                    conf=("pass_flag", "mean"),
                    is_bubble=("is_bubble_regime", "first"),
                    hit_top_120=("hit_top_120", "first"),
                    dd_120=("dd_120", "first"),
                )
            )
            alarm = agg["conf"].to_numpy(float) >= alarm_q
            is_bub = agg["is_bubble"].to_numpy(bool)
            is_norm = ~is_bub
            hit_top = agg["hit_top_120"].to_numpy(bool)
            dd20 = agg["dd_120"].to_numpy(float) >= 0.20
            calm_fp_pool = is_norm & (~hit_top) & (agg["dd_120"].to_numpy(float) < 0.15)

            n_alarm = int(np.sum(alarm))
            n_alarm_norm = int(np.sum(alarm & is_norm))
            n_alarm_bub = int(np.sum(alarm & is_bub))
            filter_rows.append(
                {
                    "mode": mode,
                    "c_star": float(c_star),
                    "scale": scale,
                    "variant": vname,
                    "alarm_q": float(alarm_q),
                    "n_dates": int(len(agg)),
                    "n_alarm_total": n_alarm,
                    "n_alarm_bubble": n_alarm_bub,
                    "n_alarm_normal": n_alarm_norm,
                    "bubble_recall": float(np.mean(alarm[is_bub])) if np.any(is_bub) else float("nan"),
                    "normal_alarm_rate": float(np.mean(alarm[is_norm])) if np.any(is_norm) else float("nan"),
                    "calm_fp_rate": float(np.mean(alarm[calm_fp_pool])) if np.any(calm_fp_pool) else float("nan"),
                    "top120_recall": float(np.mean(alarm[hit_top])) if np.any(hit_top) else float("nan"),
                    "a1_top120_all": float(np.mean(hit_top[alarm])) if n_alarm else float("nan"),
                    "a1_top120_normal": float(np.mean(hit_top[alarm & is_norm])) if n_alarm_norm else float("nan"),
                    "a1_dd20_all": float(np.mean(dd20[alarm])) if n_alarm else float("nan"),
                    "a1_dd20_normal": float(np.mean(dd20[alarm & is_norm])) if n_alarm_norm else float("nan"),
                }
            )
    return {"mode": mode, "c_star": float(c_star), "window_stats": win_stats, "filter_eval": filter_rows}


def _normal_pool_worker(task: tuple[str, str, np.ndarray, tuple[int, ...], bool, float]) -> list[dict[str, Any]]:
    sym, asof, y_slice, windows, hit_top, dd120 = task
    prev_inside = core.ALLOW_INSIDE
    core.ALLOW_INSIDE = True
    try:
        end_idx = len(y_slice) - 1
        rows: list[dict[str, Any]] = []
        for n in windows:
            if end_idx + 1 < n:
                continue
            y = y_slice[end_idx + 1 - n : end_idx + 1]
            t = np.arange(n, dtype=float)
            lo, hi = v2_bounds(n)
            r1 = tcgrid_lm(t, y, lo, hi, seed=0, n_random=10)
            r2 = de_lbfgsb(t, y, lo, hi, seed=0)
            best = r2 if r2.sse < r1.sse else r1
            rec = _row_from_fit(y, best.theta, optimizer="g3", seconds=0.0, nfev=0)
            en = enrich_rules(pd.DataFrame([rec]))
            if not bool(en["box"].iloc[0]):
                continue
            dt = float(n - 1)
            tc_hat = float(best.theta[0])
            prof = compute_tc_profile(
                y,
                tc_bounds=(dt + F2_TC_EXT_FRAC[0] * dt, dt + F2_TC_EXT_FRAC[1] * dt),
                m_bounds=F2_M_BOUNDS_BOX,
                w_bounds=F2_W_BOUNDS_BOX,
                n_tc=41,
                n_m=12,
                n_w=16,
                polish=True,
                max_nfev=30,
                extra_tcs=(tc_hat,),
                allow_inside=True,
            )
            anchor = int(np.argmin(np.abs(prof["tcs"] - tc_hat)))
            row: dict[str, Any] = {
                "symbol": sym,
                "date": asof,
                "n": int(n),
                "scale": scale_for_window(int(n)),
                "hit_top_120": bool(hit_top),
                "dd_120": float(dd120),
            }
            for c in (0.02, 0.05, 0.10):
                iv = extract_contiguous_interval(prof["tcs"], prof["prof_sse"], c, anchor_idx=anchor)
                tag = f"c{int(round(c * 100)):02d}"
                row[f"w_{tag}"] = iv["width"]
                row[f"wf_{tag}"] = iv["width"] / dt
            rows.append(row)
        return rows
    finally:
        core.ALLOW_INSIDE = prev_inside


def summarize_normal_alarm_pool(pool_df: pd.DataFrame) -> dict[str, Any]:
    """Summarize window-level and date-level FP/TP survival on real 2019-2024 box alarm pool."""
    if pool_df.empty:
        return {"window_summary": [], "date_summary": []}
    win_summary = []
    for label, sub in (
        ("ALL_2019_2024_box", pool_df),
        ("FP_no_top120", pool_df[~pool_df["hit_top_120"]]),
        ("FP_calm_dd_lt_15", pool_df[(~pool_df["hit_top_120"]) & (pool_df["dd_120"] < 0.15)]),
        ("TP_hit_top120", pool_df[pool_df["hit_top_120"]]),
    ):
        if sub.empty:
            continue
        rec: dict[str, Any] = {"group": label, "n_windows": int(len(sub))}
        for tag in ("c02", "c05", "c10"):
            w = sub[f"w_{tag}"].to_numpy(float)
            wf = sub[f"wf_{tag}"].to_numpy(float)
            rec[f"med_d_{tag}"] = float(np.median(w))
            rec[f"med_wf_{tag}"] = float(np.median(wf))
            rec[f"lt60_{tag}"] = float(np.mean(w < 60.0))
        win_summary.append(rec)

    date_summary = []
    for scale in ("6-12m", "12-24m"):
        sub = pool_df[pool_df["scale"] == scale]
        if sub.empty:
            continue
        dates = sub.groupby(["symbol", "date"], as_index=False).agg(
            n_win=("n", "size"),
            hit=("hit_top_120", "first"),
            dd120=("dd_120", "first"),
            n_lt60_c02=("w_c02", lambda s: int((s < 60.0).sum())),
            n_lt60_c05=("w_c05", lambda s: int((s < 60.0).sum())),
            n_lt60_c10=("w_c10", lambda s: int((s < 60.0).sum())),
        )
        tp = dates[dates["hit"]]
        fp = dates[~dates["hit"]]
        calm = dates[(~dates["hit"]) & (dates["dd120"] < 0.15)]
        a1_base = float(dates["hit"].mean())
        for c_val, tag in ((0.02, "c02"), (0.05, "c05"), (0.10, "c10")):
            col = f"n_lt60_{tag}"
            kept = dates[dates[col] >= 1]
            date_summary.append(
                {
                    "scale": scale,
                    "c": c_val,
                    "n_alarm_dates": int(len(dates)),
                    "n_tp": int(len(tp)),
                    "n_fp": int(len(fp)),
                    "n_calm_fp": int(len(calm)),
                    "n_kept": int(len(kept)),
                    "tp_survival": float((tp[col] >= 1).mean()) if len(tp) else float("nan"),
                    "fp_survival": float((fp[col] >= 1).mean()) if len(fp) else float("nan"),
                    "calm_fp_survival": float((calm[col] >= 1).mean()) if len(calm) else float("nan"),
                    "a1_base": a1_base,
                    "a1_f2": float(kept["hit"].mean()) if len(kept) else float("nan"),
                }
            )
    return {"window_summary": win_summary, "date_summary": date_summary}


def run_f2_normal_alarm_pool(
    *,
    symbols: tuple[str, ...] = AUDIT_SYMBOLS,
    history_dir: Path | None = None,
    frozen_root: Path | None = None,
    stride: int = 2,
    workers: int = 16,
) -> dict[str, Any]:
    """Supplemental high-power F2 verification across real 2019-2024 history.json alarm weeks."""
    hdir = Path(history_dir) if history_dir is not None else ROOT / "web" / "mock" / "data"
    t0 = time.perf_counter()
    tasks = []
    for sym in symbols:
        hpath = hdir / f"{sym}_history.json"
        if not hpath.exists():
            continue
        logp = load_frozen_logp(sym, frozen_root=frozen_root)
        cal = logp.index
        lp = logp.to_numpy(dtype=float)
        tpos = np.sort(cal.get_indexer(compute_top_event_dates(logp)))
        payload = json.loads(hpath.read_text(encoding="utf-8"))
        alarm_dates = sorted(
            {
                str(f["asof"])
                for f in (payload.get("frames") or [])
                if "2019-01-01" <= str(f.get("asof", "")) <= "2024-12-31"
                and (
                    float((f.get("conf") or {}).get("6-12m") or 0.0) >= 0.05
                    or float((f.get("conf") or {}).get("12-24m") or 0.0) >= 0.05
                )
            }
        )[:: max(1, int(stride))]
        for asof in alarm_dates:
            actual = resolve_trading_date(cal, asof)
            end_idx = int(cal.get_indexer([actual])[0])
            if end_idx + 1 < max(AUDIT_WINDOWS):
                continue
            nxt_i = int(np.searchsorted(tpos, end_idx, side="right"))
            hit_top = bool(nxt_i < len(tpos) and (tpos[nxt_i] - end_idx) <= 120)
            fwd = lp[end_idx + 1 : end_idx + 121]
            dd120 = float(1.0 - np.exp(fwd.min() - lp[end_idx])) if len(fwd) == 120 else float("nan")
            tasks.append((sym, str(actual.date()), lp[: end_idx + 1], AUDIT_WINDOWS, hit_top, dd120))

    if not tasks:
        return {"n_dates_scanned": 0, "n_box_windows": 0, "runtime_seconds": 0.0, "window_summary": [], "date_summary": []}
    eff_w = max(1, min(int(workers), len(tasks)))
    if eff_w > 1:
        with ProcessPoolExecutor(max_workers=eff_w) as pool:
            parts = list(pool.map(_normal_pool_worker, tasks))
    else:
        parts = [_normal_pool_worker(t) for t in tasks]
    rows = [r for p in parts for r in p]
    pool_df = pd.DataFrame(rows)
    summary = summarize_normal_alarm_pool(pool_df)
    return {
        "n_dates_scanned": len(tasks),
        "n_dates_with_box": int(pool_df[["symbol", "date"]].drop_duplicates().shape[0]) if not pool_df.empty else 0,
        "n_box_windows": int(len(pool_df)),
        "runtime_seconds": round(time.perf_counter() - t0, 2),
        **summary,
    }


# ---------------------------------------------------------------------------
# End-to-End Orchestrator
# ---------------------------------------------------------------------------

def run_audit(
    *,
    workers: int = 16,
    synth_seeds: int = 40,
    synth_n: int = 250,
    quick: bool = False,
    frozen_root: Path | None = None,
) -> dict[str, Any]:
    t_start = time.perf_counter()
    windows = (130, 170, 210, 250, 300, 380, 460) if quick else AUDIT_WINDOWS
    n_seeds = 10 if quick else int(synth_seeds)

    sample_grid, series_map = build_sample_grid(AUDIT_SYMBOLS, frozen_root=frozen_root, quick=quick)
    opt_tasks = []
    for meta in sample_grid:
        lp = series_map[meta["symbol"]].to_numpy(dtype=float)
        y_slice = lp[: meta["end_idx"] + 1]
        opt_tasks.append((meta, y_slice, windows, 10, True))

    synth_tasks = [
        (spec, seed, int(synth_n))
        for spec in SYNTH_SCENARIOS
        for seed in range(n_seeds)
    ]

    eff_workers = max(1, int(workers))
    pool_ctx = ProcessPoolExecutor(max_workers=eff_workers) if eff_workers > 1 else None
    try:
        # --- Experiment 1: 3-Optimizer Consistency Audit ---
        t0 = time.perf_counter()
        print(
            f"[exp1] running {len(opt_tasks)} as-of pairs x {len(windows)} windows "
            f"= {len(opt_tasks) * len(windows)} windows on {eff_workers} workers...",
            flush=True,
        )
        if pool_ctx is not None:
            parts = list(pool_ctx.map(_opt_worker, opt_tasks))
        else:
            parts = [_opt_worker(t) for t in opt_tasks]
        opt_rows = [row for part in parts for row in part]
        opt_df = enrich_rules(pd.DataFrame(opt_rows))
        conf_df = compute_scale_confidence(opt_df)
        exp1_sec = time.perf_counter() - t0
        print(f"[exp1] done in {exp1_sec:.1f}s", flush=True)

        g3_df = opt_df[opt_df["optimizer"] == "g3"].copy()

        # --- Experiment 2a: F2 Synthetic Calibration & Null Benchmark ---
        t1 = time.perf_counter()
        print(f"[exp2a] running {len(synth_tasks)} synthetic series...", flush=True)
        if pool_ctx is not None:
            synth_rows = list(pool_ctx.map(_f2_synth_worker, synth_tasks))
        else:
            synth_rows = [_f2_synth_worker(t) for t in synth_tasks]
        synth_df = pd.DataFrame(synth_rows)
        synth_ext_summary = summarize_f2_synthetic(synth_df, mode="ext")
        synth_fut_summary = summarize_f2_synthetic(synth_df, mode="fut")
        c_star_ext = select_calibrated_c(synth_ext_summary)
        c_star_fut = select_calibrated_c(synth_fut_summary)
        exp2a_sec = time.perf_counter() - t1
        print(f"[exp2a] done in {exp2a_sec:.1f}s (c*_ext={c_star_ext}, c*_fut={c_star_fut})", flush=True)

        # --- Experiment 2b: F2 Real Frozen A-Share Benchmark ---
        t2 = time.perf_counter()
        meta_lookup = {(m["symbol"], m["date"]): m["end_idx"] for m in sample_grid}
        box_g3 = g3_df[g3_df["box"]].copy()
        real_f2_tasks = []
        for rec in box_g3.to_dict("records"):
            end_idx = meta_lookup[(rec["symbol"], rec["date"])]
            n = int(rec["n"])
            lp = series_map[rec["symbol"]].to_numpy(dtype=float)
            y = lp[end_idx + 1 - n : end_idx + 1]
            real_f2_tasks.append((rec, y))

        print(f"[exp2b] running F2 profile on {len(real_f2_tasks)} real g3 box-qualified windows...", flush=True)
        if real_f2_tasks:
            if pool_ctx is not None:
                f2_real_rows = list(pool_ctx.map(_f2_real_worker, real_f2_tasks))
            else:
                f2_real_rows = [_f2_real_worker(t) for t in real_f2_tasks]
            f2_real_df = pd.DataFrame(f2_real_rows)
        else:
            f2_real_df = pd.DataFrame()
        exp2b_sec = time.perf_counter() - t2
        print(f"[exp2b] done in {exp2b_sec:.1f}s", flush=True)
    finally:
        if pool_ctx is not None:
            pool_ctx.shutdown(wait=True)

    pairs = [
        ("g3", "tcgrid_lm"),
        ("de_trf", "g3"),
        ("de_trf", "tcgrid_lm"),
        ("de_trf_cold", "g3"),
        ("de_trf", "de_trf_cold"),
    ]
    pair_summaries = [compare_optimizer_pair(opt_df, a, b) for a, b in pairs]
    scale_comparisons = []
    gate_verdicts = []
    for ps in pair_summaries:
        sc_rows = compare_scale_confidence(conf_df, ps["opt_a"], ps["opt_b"])
        scale_comparisons.extend(sc_rows)
        if ps["pair"] in ("g3_vs_tcgrid_lm", "de_trf_vs_g3", "de_trf_vs_tcgrid_lm", "de_trf_cold_vs_g3"):
            gate_verdicts.append(evaluate_parity_gate(ps, sc_rows))

    strat_rows = (
        stratified_sse_gap(opt_df, "tcgrid_lm", "g3", ref_opt="g3")
        + stratified_sse_gap(opt_df, "de_trf", "g3", ref_opt="g3")
        + stratified_sse_gap(opt_df, "de_trf_cold", "g3", ref_opt="g3")
    )
    g3_de_share = float((g3_df["g3_src"] == "de_lbfgsb").mean())

    real_ext_eval = summarize_f2_real(g3_df, f2_real_df, c_star=c_star_ext, mode="ext", alarm_q=0.05)
    real_ext_eval_q10 = summarize_f2_real(g3_df, f2_real_df, c_star=c_star_ext, mode="ext", alarm_q=0.10)
    real_fut_eval = summarize_f2_real(g3_df, f2_real_df, c_star=c_star_fut, mode="fut", alarm_q=0.05)
    real_ext_c05 = summarize_f2_real(g3_df, f2_real_df, c_star=0.05, mode="ext", alarm_q=0.05)
    real_ext_c10 = summarize_f2_real(g3_df, f2_real_df, c_star=0.10, mode="ext", alarm_q=0.05)

    total_sec = time.perf_counter() - t_start
    return {
        "meta": {
            "frozen_root": str(resolve_frozen_root(frozen_root)),
            "symbols": list(AUDIT_SYMBOLS),
            "n_asof_pairs": len(sample_grid),
            "n_bubble_pairs": sum(1 for m in sample_grid if m["is_bubble_regime"]),
            "n_normal_pairs": sum(1 for m in sample_grid if not m["is_bubble_regime"]),
            "n_hit_top_120_pairs": sum(1 for m in sample_grid if m["hit_top_120"]),
            "windows": list(windows),
            "n_windows_per_optimizer": int(len(g3_df)),
            "n_g3_box_windows": int(len(box_g3)),
            "g3_de_win_share": g3_de_share,
            "synth_seeds_per_scenario": n_seeds,
            "synth_n": int(synth_n),
            "workers": int(workers),
            "quick": bool(quick),
            "runtime_seconds": {
                "exp1_optimizers": round(exp1_sec, 2),
                "exp2a_f2_synth": round(exp2a_sec, 2),
                "exp2b_f2_real": round(exp2b_sec, 2),
                "total": round(total_sec, 2),
            },
        },
        "exp1": {
            "pair_summaries": pair_summaries,
            "scale_comparisons": scale_comparisons,
            "gate_verdicts": gate_verdicts,
            "stratified_sse": strat_rows,
            "runtime_by_optimizer": {
                opt: {
                    "median_sec": float(grp["seconds"].median()),
                    "mean_sec": float(grp["seconds"].mean()),
                    "total_cpu_sec": float(grp["seconds"].sum()),
                    "median_nfev": float(grp["nfev"].median()),
                }
                for opt, grp in opt_df.groupby("optimizer")
            },
        },
        "exp2": {
            "c_star_ext": c_star_ext,
            "c_star_fut": c_star_fut,
            "synth_ext": synth_ext_summary,
            "synth_fut": synth_fut_summary,
            "real_ext_q05": real_ext_eval,
            "real_ext_q10": real_ext_eval_q10,
            "real_fut_q05": real_fut_eval,
            "real_ext_c05_q05": real_ext_c05,
            "real_ext_c10_q05": real_ext_c10,
        },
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
    ap.add_argument("--workers", type=int, default=min(16, max(1, (os.cpu_count() or 4) - 2)))
    ap.add_argument("--synth-seeds", type=int, default=40)
    ap.add_argument("--synth-n", type=int, default=250)
    ap.add_argument("--quick", action="store_true", help="Reduced grid for smoke checks")
    ap.add_argument("--include-normal-pool", action="store_true", help="Also run high-power 2019-2024 alarm-pool F2 stress check")
    ap.add_argument("--out-json", type=Path, default=None, help="Optional path to dump full JSON results")
    args = ap.parse_args(argv)

    result = run_audit(workers=args.workers, synth_seeds=args.synth_seeds, synth_n=args.synth_n, quick=args.quick)
    if args.include_normal_pool:
        result["exp2"]["normal_alarm_pool"] = run_f2_normal_alarm_pool(workers=args.workers)
    clean = _json_clean(result)
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(clean, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    rt = clean["meta"]["runtime_seconds"]
    print(
        f"Stage 3A audit complete in {rt['total']}s "
        f"(exp1={rt['exp1_optimizers']}s, exp2a={rt['exp2a_f2_synth']}s, exp2b={rt['exp2b_f2_real']}s)"
    )
    print(
        f"Sample: {clean['meta']['n_asof_pairs']} as-of pairs "
        f"({clean['meta']['n_bubble_pairs']} bubble, {clean['meta']['n_normal_pairs']} normal), "
        f"{clean['meta']['n_windows_per_optimizer']} windows/optimizer, "
        f"{clean['meta']['n_g3_box_windows']} g3 box-qualified windows."
    )
    print("\n--- Exp 1 Gate Verdicts ---")
    for g in clean["exp1"]["gate_verdicts"]:
        print(
            f"  {g['pair']:20s}: PASS={g['pass']!s:5s} | worse>1e-3={g['sse_worse_1e3']:.4f} "
            f"| min_r={g['min_pearson_r']:.4f} | max_MAE={g['max_conf_mae']:.4f} "
            f"| min_J(0.05)={g['min_jaccard_q05']:.3f} | med_J={g['median_jaccard_all']:.3f}"
        )
    print(f"\n--- Exp 2 Calibrated c* (ext={clean['exp2']['c_star_ext']}, fut={clean['exp2']['c_star_fut']}) ---")
    for r in clean["exp2"]["synth_ext"]:
        if r["c"] == clean["exp2"]["c_star_ext"]:
            cov = f"{r['coverage']:.3f}" if r["coverage"] is not None else "  N/A"
            print(
                f"  [ext c={r['c']}] {r['scenario']:18s}: wfrac_med={r['wfrac_med']:.3f} "
                f"(>=0.50: {r['frac_wfrac_ge_50']:.2f}) cov={cov} box_rate={r['box_rate']:.2f}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
