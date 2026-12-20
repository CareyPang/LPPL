"""Prais-Winsten AR(1)-GLS, Lin-Ren-Sornette (2014) mean-reversion diagnostics,
and Whitened F2 profile t_c identifiability for LPPLS fitting.

Implements:
  1. Exact Prais-Winsten transformation P(rho) for stationary AR(1) residuals
     e_t = rho * e_{t-1} + u_t, with exact concentrated Gaussian negative
     log-likelihood:
         NLL(theta, rho) = (n / 2) * ln(SSE_PW / n) - (1 / 2) * ln(1 - rho^2)
     so optimizing rho cannot trivially degenerate to rho -> 1.
  2. Two-step / iterated Feasible GLS (FGLS-TRF) and concentrated MLE solvers
     under LPPLS_BOX=v2 (ALLOW_INSIDE=True) without modifying production core.py
     or optimizers.py.
  3. Lin-Ren-Sornette (2014) mean-reversion diagnostics: raw residual lag-1
     persistence rho_hat, mean-reversion half-life, Dickey-Fuller t-stats
     (with and without intercept), whitened residual autocorrelation rho_u,
     and Durbin-Watson statistic.
  4. Whitened F2 profile t_c range on the concentrated GLS objective (plus
     optional fixed-rho GLS and OLS profile baselines for direct comparison),
     extracting contiguous threshold-crossing intervals with linear boundary
     interpolation.

Zero network calls, zero exchange_calendars dependency, zero global mutation
(core.ALLOW_INSIDE is never permanently altered; allow_inside is passed
explicitly to core.design).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import least_squares, minimize, minimize_scalar

from . import core
from .core import K_LPPLS, MIN_DT, design

RHO_CLIP = 0.99
EPS_SSE = 1e-18


@dataclass
class GLSFitResult:
    """Full result bundle from a single LPPLS Prais-Winsten GLS or OLS fit."""

    theta: np.ndarray  # [tc, m, w]
    beta: np.ndarray  # [A, B, C1, C2]
    nll: float  # concentrated Gaussian negative log-likelihood
    sse_pw: float  # whitened residual sum of squares ||P(rho)(y - X beta)||^2
    sse_raw: float  # raw level residual sum of squares ||y - X beta||^2
    rho: float  # AR(1) coefficient used in Prais-Winsten transform
    r2_raw: float  # level R^2
    r2_pw: float  # whitened R^2
    n: int
    nfev: int
    seconds: float
    method: str
    diagnostics: dict[str, float] = field(default_factory=dict)

    @property
    def tc(self) -> float:
        return float(self.theta[0])

    @property
    def m(self) -> float:
        return float(self.theta[1])

    @property
    def w(self) -> float:
        return float(self.theta[2])

    @property
    def A(self) -> float:
        return float(self.beta[0])

    @property
    def B(self) -> float:
        return float(self.beta[1])

    @property
    def C1(self) -> float:
        return float(self.beta[2])

    @property
    def C2(self) -> float:
        return float(self.beta[3])

    @property
    def C(self) -> float:
        return float(np.hypot(self.C1, self.C2))

    @property
    def ahead(self) -> float:
        return float(self.tc - (self.n - 1))

    @property
    def damping(self) -> float:
        c = self.C
        return float(self.m * abs(self.B) / (self.w * c)) if c > 0 else float("inf")

    @property
    def osc(self) -> float:
        t2 = float(self.n - 1)
        return float(self.w / 2.0 * np.log(max(abs(self.tc), MIN_DT) / max(abs(self.tc - t2), MIN_DT)))

    @property
    def passes_box(self) -> bool:
        """Canonical v2 production box: B<0, m in [0.1,0.9], w in [6,13], ahead in [0,90]."""
        return bool(
            np.isfinite(self.B)
            and self.B < 0.0
            and 0.1 <= self.m <= 0.9
            and 6.0 <= self.w <= 13.0
            and 0.0 <= self.ahead <= 90.0
        )


@dataclass
class ProfileIntervalResult:
    """Contiguous t_c profile range from Whitened F2 (or OLS F2 baseline)."""

    mode: str  # e.g. "gls_conc", "gls_fixed", "ols"
    tc_grid: np.ndarray
    profile_obj: np.ndarray
    profile_delta: np.ndarray
    profile_rho: np.ndarray
    tc_min: float
    obj_min: float
    rho_at_min: float
    anchor_tc: float
    threshold: float
    lo_tc: float
    hi_tc: float
    width: float
    width_frac: float
    hits_left_bound: bool
    hits_right_bound: bool
    n_segments_below: int


# ---------------------------------------------------------------------------
# Core Prais-Winsten Linear Algebra & Concentrated Log-Likelihood
# ---------------------------------------------------------------------------


def v2_search_bounds(n: int) -> tuple[np.ndarray, np.ndarray]:
    """Exact LPPLS_BOX=v2 nonlinear search bounds for window length n."""
    dt = float(n - 1)
    lo = np.array([dt - 0.2 * dt, 0.01, 1.0], dtype=np.float64)
    hi = np.array([dt + 0.2 * dt, 2.0, 50.0], dtype=np.float64)
    return lo, hi


def prais_winsten_transform(
    X: np.ndarray,
    y: np.ndarray,
    rho: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Apply exact stationary AR(1) Prais-Winsten transformation P(rho).

    Row 0 is scaled by sqrt(1 - rho^2); rows t >= 1 become z_t - rho * z_{t-1}.
    Supports single 2D design X of shape (n, k) or batched (..., n, k).
    """
    r = float(np.clip(rho, -RHO_CLIP, RHO_CLIP))
    s0 = math.sqrt(max(1.0 - r * r, 1e-12))

    wy = np.empty_like(y, dtype=np.float64)
    wy[..., 0] = s0 * y[..., 0]
    wy[..., 1:] = y[..., 1:] - r * y[..., :-1]

    wX = np.empty_like(X, dtype=np.float64)
    wX[..., 0, :] = s0 * X[..., 0, :]
    wX[..., 1:, :] = X[..., 1:, :] - r * X[..., :-1, :]
    return wX, wy


def estimate_ar1_rho(resid: np.ndarray, *, clip: float = RHO_CLIP) -> float:
    """Estimate lag-1 AR(1) coefficient rho_hat = sum(e_t e_{t-1}) / sum(e_{t-1}^2)."""
    e = np.asarray(resid, dtype=np.float64)
    if len(e) < 3 or not np.all(np.isfinite(e)):
        return 0.0
    den = float(e[:-1] @ e[:-1])
    if den <= EPS_SSE:
        return 0.0
    num = float(e[1:] @ e[:-1])
    return float(np.clip(num / den, -clip, clip))


def concentrated_nll(sse_pw: float, rho: float, n: int) -> float:
    """Concentrated Gaussian negative log-likelihood for stationary AR(1):

        NLL = (n / 2) * ln(sse_pw / n) - (1 / 2) * ln(1 - rho^2)

    Up to additive constant (n / 2) * (1 + ln(2 * pi)).
    """
    if not np.isfinite(sse_pw) or sse_pw <= 0.0 or n <= 0:
        return float("inf")
    r = float(np.clip(rho, -RHO_CLIP, RHO_CLIP))
    jac = max(1.0 - r * r, 1e-12)
    return float(0.5 * n * math.log(max(sse_pw, EPS_SSE) / n) - 0.5 * math.log(jac))


def effective_sse(sse_pw: float, rho: float, n: int) -> float:
    """Scale-equivalent whitened SSE = sse_pw / (1 - rho^2)^(1/n), monotone with NLL."""
    if not np.isfinite(sse_pw) or sse_pw <= 0.0 or n <= 0:
        return float("inf")
    r = float(np.clip(rho, -RHO_CLIP, RHO_CLIP))
    jac = max(1.0 - r * r, 1e-12)
    return float(sse_pw / (jac ** (1.0 / n)))


def gls_lin_fit(
    t: np.ndarray,
    y: np.ndarray,
    tc: float,
    m: float,
    w: float,
    *,
    rho: float | None = None,
    n_iter: int = 2,
    allow_inside: bool = True,
    k: int = K_LPPLS,
) -> tuple[float, float, float, np.ndarray | None]:
    """Conditional linear elimination under Prais-Winsten AR(1)-GLS.

    Returns ``(nll, sse_pw, rho_used, beta)``.
    If ``rho`` is None, estimates rho_hat via ``n_iter`` steps of iterated
    Prais-Winsten FGLS starting from OLS residuals.
    """
    X = design(t, tc, m, w, k=k, allow_inside=allow_inside)
    if X is None or not np.all(np.isfinite(X)):
        return float("inf"), float("inf"), float("nan"), None

    n = len(y)
    try:
        if rho is not None:
            r_use = float(np.clip(rho, -RHO_CLIP, RHO_CLIP))
            wX, wy = prais_winsten_transform(X, y, r_use)
            beta, *_ = np.linalg.lstsq(wX, wy, rcond=None)
            u = wy - wX @ beta
        else:
            beta, *_ = np.linalg.lstsq(X, y, rcond=None)
            e = y - X @ beta
            r_use = 0.0
            u = e
            steps = max(1, int(n_iter))
            for _ in range(steps):
                r_new = estimate_ar1_rho(e)
                wX, wy = prais_winsten_transform(X, y, r_new)
                beta, *_ = np.linalg.lstsq(wX, wy, rcond=None)
                u = wy - wX @ beta
                e = y - X @ beta
                if abs(r_new - r_use) < 1e-5:
                    r_use = r_new
                    break
                r_use = r_new
    except np.linalg.LinAlgError:
        return float("inf"), float("inf"), float("nan"), None

    sse_pw = float(u @ u)
    if not np.isfinite(sse_pw) or not np.all(np.isfinite(beta)):
        return float("inf"), float("inf"), float("nan"), None
    nll = concentrated_nll(sse_pw, r_use, n)
    return nll, sse_pw, r_use, beta


def gls_lin_fit_mle(
    t: np.ndarray,
    y: np.ndarray,
    tc: float,
    m: float,
    w: float,
    *,
    allow_inside: bool = True,
    k: int = K_LPPLS,
) -> tuple[float, float, float, np.ndarray | None]:
    """Exact 1D profile MLE over rho in [-0.99, 0.99] for fixed theta."""
    X = design(t, tc, m, w, k=k, allow_inside=allow_inside)
    if X is None or not np.all(np.isfinite(X)):
        return float("inf"), float("inf"), float("nan"), None
    n = len(y)

    def _obj(r: float) -> float:
        wX, wy = prais_winsten_transform(X, y, r)
        try:
            b, *_ = np.linalg.lstsq(wX, wy, rcond=None)
        except np.linalg.LinAlgError:
            return float("inf")
        u = wy - wX @ b
        s = float(u @ u)
        return concentrated_nll(s, r, n)

    res = minimize_scalar(_obj, bounds=(-RHO_CLIP, RHO_CLIP), method="bounded", options={"xatol": 1e-4})
    r_opt = float(np.clip(res.x, -RHO_CLIP, RHO_CLIP))
    return gls_lin_fit(t, y, tc, m, w, rho=r_opt, allow_inside=allow_inside, k=k)


# ---------------------------------------------------------------------------
# Lin-Ren-Sornette (2014) Mean-Reverting Residual Diagnostics
# ---------------------------------------------------------------------------


def dickey_fuller_t(resid: np.ndarray, *, with_const: bool = True) -> float:
    """Dickey-Fuller unit-root t-statistic on residual series e_t.

    Regresses delta_e_t = (c +) gamma * e_{t-1} + eps_t; returns t_gamma.
    More negative values indicate stronger mean reversion (stationarity).
    Asymptotic 5% critical values: ~ -2.86 (with_const=True), ~ -1.95 (False).
    """
    e = np.asarray(resid, dtype=np.float64)
    if len(e) < 6 or not np.all(np.isfinite(e)):
        return float("nan")
    de = np.diff(e)
    e1 = e[:-1]
    if float(e1 @ e1) <= EPS_SSE:
        return float("nan")
    Z = np.column_stack([np.ones_like(e1), e1]) if with_const else e1[:, None]
    try:
        coef, *_ = np.linalg.lstsq(Z, de, rcond=None)
        res = de - Z @ coef
        dof = max(1, len(de) - Z.shape[1])
        s2 = float(res @ res) / dof
        cov = s2 * np.linalg.pinv(Z.T @ Z)
        idx = 1 if with_const else 0
        se = math.sqrt(max(float(cov[idx, idx]), 0.0))
        if se <= 1e-18:
            return float("nan")
        return float(coef[idx] / se)
    except np.linalg.LinAlgError:
        return float("nan")


def mean_reversion_half_life(rho: float) -> float:
    """Discrete AR(1) mean-reversion half-life in bars: -ln(2) / ln(rho)."""
    if not np.isfinite(rho):
        return float("nan")
    if rho <= 0.0:
        return 0.0
    if rho >= 1.0:
        return float("inf")
    return float(-math.log(2.0) / math.log(rho))


def residual_diagnostics(
    t: np.ndarray,
    y: np.ndarray,
    tc: float,
    m: float,
    w: float,
    beta: np.ndarray,
    *,
    rho_pw: float | None = None,
    allow_inside: bool = True,
) -> dict[str, float]:
    """Compute Lin-Ren-Sornette (2014) stationarity & whitening diagnostics."""
    X = design(t, tc, m, w, allow_inside=allow_inside)
    if X is None or beta is None or not np.all(np.isfinite(X)):
        return {
            "rho_raw": float("nan"),
            "half_life": float("nan"),
            "half_life_frac": float("nan"),
            "df_t": float("nan"),
            "df_t0": float("nan"),
            "rho_u": float("nan"),
            "dw_raw": float("nan"),
            "dw_u": float("nan"),
            "sse_raw": float("nan"),
            "sse_pw": float("nan"),
            "r2_raw": float("nan"),
            "r2_pw": float("nan"),
        }
    n = len(y)
    e = y - X @ beta
    sse_raw = float(e @ e)
    sst_raw = float(np.sum((y - np.mean(y)) ** 2))
    r2_raw = float(1.0 - sse_raw / sst_raw) if sst_raw > EPS_SSE else float("nan")

    rho_raw = estimate_ar1_rho(e, clip=0.9999)
    hl = mean_reversion_half_life(rho_raw)
    hl_frac = float(hl / n) if np.isfinite(hl) else float("inf")
    df_t = dickey_fuller_t(e, with_const=True)
    df_t0 = dickey_fuller_t(e, with_const=False)
    dw_raw = float(np.sum(np.diff(e) ** 2) / sse_raw) if sse_raw > EPS_SSE else float("nan")

    r_use = float(np.clip(rho_raw if rho_pw is None else rho_pw, -RHO_CLIP, RHO_CLIP))
    wX, wy = prais_winsten_transform(X, y, r_use)
    u = wy - wX @ beta
    sse_pw = float(u @ u)
    sst_pw = float(np.sum((wy - np.mean(wy)) ** 2))
    r2_pw = float(1.0 - sse_pw / sst_pw) if sst_pw > EPS_SSE else float("nan")
    rho_u = estimate_ar1_rho(u, clip=0.9999)
    dw_u = float(np.sum(np.diff(u) ** 2) / sse_pw) if sse_pw > EPS_SSE else float("nan")

    return {
        "rho_raw": float(rho_raw),
        "half_life": float(hl),
        "half_life_frac": float(hl_frac),
        "df_t": float(df_t),
        "df_t0": float(df_t0),
        "rho_u": float(rho_u),
        "dw_raw": float(dw_raw),
        "dw_u": float(dw_u),
        "sse_raw": float(sse_raw),
        "sse_pw": float(sse_pw),
        "r2_raw": float(r2_raw),
        "r2_pw": float(r2_pw),
    }


# ---------------------------------------------------------------------------
# Fast Vectorized Batched PW-GLS Grid Search & Nonlinear Solvers
# ---------------------------------------------------------------------------


def grid_profile_pw(
    t: np.ndarray,
    y: np.ndarray,
    tcs: np.ndarray,
    ms: np.ndarray,
    ws: np.ndarray,
    rho: float,
    *,
    allow_inside: bool = True,
) -> np.ndarray:
    """Batched SVD evaluation of Prais-Winsten SSE_PW on (n_tc, n_m, n_w) grid at fixed rho."""
    r = float(np.clip(rho, -RHO_CLIP, RHO_CLIP))
    s0 = math.sqrt(max(1.0 - r * r, 1e-12))
    n = len(t)

    wy = np.empty(n, dtype=np.float64)
    wy[0] = s0 * y[0]
    wy[1:] = y[1:] - r * y[:-1]
    wyy = float(wy @ wy)

    w_ones = np.empty(n, dtype=np.float64)
    w_ones[0] = s0
    w_ones[1:] = 1.0 - r

    ms_arr = np.asarray(ms, dtype=np.float64)
    ws_arr = np.asarray(ws, dtype=np.float64)
    out = np.full((len(tcs), len(ms_arr), len(ws_arr)), np.inf, dtype=np.float64)

    for i, tc in enumerate(tcs):
        dt = tc - t
        if allow_inside:
            dt = np.maximum(np.abs(dt), MIN_DT)
        elif np.any(dt <= 0):
            continue
        L = np.log(dt)
        f = np.exp(np.outer(ms_arr, L))  # (n_m, n)
        ph = np.outer(ws_arr, L)  # (n_w, n)
        c, s_ = np.cos(ph), np.sin(ph)
        fm = f[:, None, :]  # (n_m, 1, n)
        X1 = np.broadcast_to(fm, (len(ms_arr), len(ws_arr), n))
        X2 = fm * c[None, :, :]
        X3 = fm * s_[None, :, :]

        # Apply Prais-Winsten transform directly to columns 1..3 (col 0 is w_ones)
        wX = np.empty((len(ms_arr), len(ws_arr), n, 4), dtype=np.float64)
        wX[..., 0] = w_ones
        for col_idx, Xc in ((1, X1), (2, X2), (3, X3)):
            wX[..., 0, col_idx] = s0 * Xc[..., 0]
            wX[..., 1:, col_idx] = Xc[..., 1:] - r * Xc[..., :-1]

        # Exact column-normalized 4x4 Gram + symmetric eigendecomposition via BLAS matmul
        col_norm = np.linalg.norm(wX, axis=-2)  # (n_m, n_w, 4)
        col_ok = np.all(col_norm > 1e-15, axis=-1)
        safe_norm = np.where(col_norm > 1e-15, col_norm, 1.0)
        wXn = wX / safe_norm[..., None, :]
        wXnT = np.swapaxes(wXn, -1, -2)  # (n_m, n_w, 4, n)
        G = wXnT @ wXn  # (n_m, n_w, 4, 4)
        rhs = (wXnT @ wy[:, None])[..., 0]  # (n_m, n_w, 4)
        eigvals, eigvecs = np.linalg.eigh(G)  # ascending eigenvalues
        tol_eig = (n * np.finfo(float).eps) ** 2
        rank_ok = col_ok & (eigvals[..., 0] > eigvals[..., -1] * tol_eig)
        proj = (np.swapaxes(eigvecs, -1, -2) @ rhs[..., None])[..., 0]
        inv_ev = np.where(eigvals > eigvals[..., -1:] * tol_eig, 1.0 / np.maximum(eigvals, 1e-300), 0.0)
        sse = wyy - np.sum((proj * proj) * inv_ev, axis=-1)
        out[i] = np.where(rank_ok & np.isfinite(sse), np.maximum(sse, EPS_SSE), np.inf)
    return out


def _pw_trf_resid(
    theta: np.ndarray,
    t: np.ndarray,
    y: np.ndarray,
    rho: float,
    allow_inside: bool,
) -> np.ndarray:
    X = design(t, float(theta[0]), float(theta[1]), float(theta[2]), allow_inside=allow_inside)
    if X is None or not np.all(np.isfinite(X)):
        return np.full_like(y, 1e3)
    wX, wy = prais_winsten_transform(X, y, rho)
    try:
        beta, *_ = np.linalg.lstsq(wX, wy, rcond=None)
        u = wy - wX @ beta
    except np.linalg.LinAlgError:
        return np.full_like(y, 1e3)
    if not np.all(np.isfinite(u)):
        return np.full_like(y, 1e3)
    return u


def fit_ols(
    t: np.ndarray,
    y: np.ndarray,
    lo: np.ndarray | None = None,
    hi: np.ndarray | None = None,
    *,
    allow_inside: bool = True,
    n_tc: int = 32,
    n_m: int = 12,
    n_w: int = 14,
    topk: int = 5,
    n_random: int = 6,
    max_nfev: int = 250,
    seed: int = 0,
) -> GLSFitResult:
    """Fast, accurate OLS LPPLS reference solver using batched SVD grid + multi-start TRF.

    Uses ``allow_inside`` explicitly without mutating ``core.ALLOW_INSIDE``.
    """
    t0 = time.perf_counter()
    n = len(y)
    if lo is None or hi is None:
        lo, hi = v2_search_bounds(n)
    lo = np.asarray(lo, dtype=np.float64)
    hi = np.asarray(hi, dtype=np.float64)

    tcs = np.linspace(lo[0], hi[0], n_tc)
    ms = np.linspace(lo[1], hi[1], n_m)
    ws = np.linspace(lo[2], hi[2], n_w)
    grid = grid_profile_pw(t, y, tcs, ms, ws, rho=0.0, allow_inside=allow_inside)
    nfev = int(grid.size)

    flat_min = grid.reshape(n_tc, -1).min(axis=1)
    order = np.argsort(flat_min)[:topk]
    starts: list[np.ndarray] = []
    for i in order:
        j, l_ = np.unravel_index(int(np.argmin(grid[i])), grid[i].shape)
        starts.append(np.array([tcs[i], ms[j], ws[l_]], dtype=np.float64))
    rng = np.random.default_rng(seed)
    for _ in range(n_random):
        starts.append(lo + rng.random(3) * (hi - lo))

    best_x = starts[0]
    best_sse = float("inf")
    for x0 in starts:
        try:
            r = least_squares(
                _pw_trf_resid,
                np.clip(x0, lo, hi),
                args=(t, y, 0.0, allow_inside),
                bounds=(lo, hi),
                method="trf",
                x_scale="jac",
                ftol=1e-11,
                xtol=1e-11,
                gtol=1e-9,
                max_nfev=max_nfev,
            )
            nfev += int(r.nfev)
            s = float(r.fun @ r.fun)
            if np.isfinite(s) and s < best_sse:
                best_sse = s
                best_x = r.x.copy()
        except Exception:  # noqa: BLE001
            continue

    nll, sse_raw, _, beta = gls_lin_fit(t, y, *best_x, rho=0.0, allow_inside=allow_inside)
    assert beta is not None
    diag = residual_diagnostics(t, y, *best_x, beta, rho_pw=0.0, allow_inside=allow_inside)
    return GLSFitResult(
        theta=best_x,
        beta=beta,
        nll=nll,
        sse_pw=sse_raw,
        sse_raw=sse_raw,
        rho=0.0,
        r2_raw=diag["r2_raw"],
        r2_pw=diag["r2_raw"],
        n=n,
        nfev=nfev,
        seconds=time.perf_counter() - t0,
        method="ols",
        diagnostics=diag,
    )


def _run_fgls_stages_1_to_3(
    t: np.ndarray,
    y: np.ndarray,
    lo: np.ndarray,
    hi: np.ndarray,
    ols_res: GLSFitResult,
    *,
    allow_inside: bool,
    n_tc: int,
    n_m: int,
    n_w: int,
    topk: int,
    n_random: int,
    stage2_max_nfev: int,
    stage3_topk: int,
    stage3_max_nfev: int,
    seed: int,
) -> tuple[GLSFitResult, list[tuple[float, np.ndarray]], int]:
    """Execute Stages 1-3 (batched PW grid + 2-pass TRF) and return 2-step FGLS result & candidates."""
    t0 = time.perf_counter()
    n = len(y)
    rho0 = float(np.clip(ols_res.diagnostics["rho_raw"], -RHO_CLIP, RHO_CLIP))

    # Stage 1: Batched PW grid search at rho0
    tcs = np.linspace(lo[0], hi[0], n_tc)
    ms = np.linspace(lo[1], hi[1], n_m)
    ws = np.linspace(lo[2], hi[2], n_w)
    grid = grid_profile_pw(t, y, tcs, ms, ws, rho=rho0, allow_inside=allow_inside)
    nfev = int(grid.size)

    flat_min = grid.reshape(n_tc, -1).min(axis=1)
    order = np.argsort(flat_min)[:topk]
    starts: list[np.ndarray] = [ols_res.theta.copy()]
    for i in order:
        j, l_ = np.unravel_index(int(np.argmin(grid[i])), grid[i].shape)
        starts.append(np.array([tcs[i], ms[j], ws[l_]], dtype=np.float64))
    rng = np.random.default_rng(seed + 17)
    for _ in range(n_random):
        starts.append(lo + rng.random(3) * (hi - lo))

    # Stage 2: Multi-start TRF at fixed rho0
    trf_candidates: list[tuple[float, np.ndarray]] = []
    for x0 in starts:
        try:
            r = least_squares(
                _pw_trf_resid,
                np.clip(x0, lo, hi),
                args=(t, y, rho0, allow_inside),
                bounds=(lo, hi),
                method="trf",
                x_scale="jac",
                ftol=1e-10,
                xtol=1e-10,
                gtol=1e-8,
                max_nfev=stage2_max_nfev,
            )
            nfev += int(r.nfev)
            s = float(r.fun @ r.fun)
            if np.isfinite(s):
                trf_candidates.append((s, r.x.copy()))
        except Exception:  # noqa: BLE001
            continue

    trf_candidates.sort(key=lambda z: z[0])
    if not trf_candidates:
        trf_candidates = [(float("inf"), ols_res.theta.copy())]

    # Stage 3: Update rho1 from best Stage-2 raw residuals and run second TRF pass
    best_x1 = trf_candidates[0][1]
    _, _, _, b1 = gls_lin_fit(t, y, *best_x1, rho=rho0, allow_inside=allow_inside)
    if b1 is not None:
        X1 = design(t, *best_x1, allow_inside=allow_inside)
        rho1 = estimate_ar1_rho(y - X1 @ b1) if X1 is not None else rho0
    else:
        rho1 = rho0

    best_fgls_x = best_x1
    best_fgls_sse = float("inf")
    stage3_starts = [c[1] for c in trf_candidates[: max(1, int(stage3_topk))]]
    for x0 in stage3_starts:
        try:
            r2 = least_squares(
                _pw_trf_resid,
                np.clip(x0, lo, hi),
                args=(t, y, rho1, allow_inside),
                bounds=(lo, hi),
                method="trf",
                x_scale="jac",
                ftol=1e-11,
                xtol=1e-11,
                gtol=1e-9,
                max_nfev=stage3_max_nfev,
            )
            nfev += int(r2.nfev)
            s2 = float(r2.fun @ r2.fun)
            if np.isfinite(s2) and s2 < best_fgls_sse:
                best_fgls_sse = s2
                best_fgls_x = r2.x.copy()
        except Exception:  # noqa: BLE001
            continue

    nll, sse_pw, rho_final, beta = gls_lin_fit(
        t, y, *best_fgls_x, rho=rho1, allow_inside=allow_inside
    )
    assert beta is not None
    diag = residual_diagnostics(t, y, *best_fgls_x, beta, rho_pw=rho_final, allow_inside=allow_inside)
    res_2step = GLSFitResult(
        theta=best_fgls_x,
        beta=beta,
        nll=nll,
        sse_pw=sse_pw,
        sse_raw=diag["sse_raw"],
        rho=rho_final,
        r2_raw=diag["r2_raw"],
        r2_pw=diag["r2_pw"],
        n=n,
        nfev=nfev,
        seconds=time.perf_counter() - t0,
        method="fgls_2step",
        diagnostics=diag,
    )
    return res_2step, trf_candidates, nfev


def _run_conc_stage_4(
    t: np.ndarray,
    y: np.ndarray,
    lo: np.ndarray,
    hi: np.ndarray,
    ols_res: GLSFitResult,
    res_2step: GLSFitResult,
    trf_candidates: list[tuple[float, np.ndarray]],
    nfev_prior: int,
    *,
    allow_inside: bool,
    n_iter_rho: int,
    stage4_maxiter: int = 120,
    stage4_nstarts: int = 3,
) -> GLSFitResult:
    """Execute Stage 4 L-BFGS-B polish directly on concentrated Gaussian NLL."""
    t0 = time.perf_counter()
    n = len(y)
    nfev = nfev_prior
    bounds_list = list(zip(lo, hi, strict=True))
    polish_starts = [res_2step.theta.copy(), ols_res.theta.copy()]
    if len(trf_candidates) >= 2:
        polish_starts.append(trf_candidates[1][1])
    polish_starts = polish_starts[: max(1, int(stage4_nstarts))]

    best_nll = float("inf")
    best_x = res_2step.theta.copy()

    def _conc_obj(th: np.ndarray) -> float:
        return gls_lin_fit(
            t,
            y,
            float(th[0]),
            float(th[1]),
            float(th[2]),
            rho=None,
            n_iter=n_iter_rho,
            allow_inside=allow_inside,
        )[0]

    for x0 in polish_starts:
        try:
            res = minimize(
                _conc_obj,
                np.clip(x0, lo, hi),
                method="L-BFGS-B",
                bounds=bounds_list,
                options=dict(maxiter=stage4_maxiter, ftol=1e-10, gtol=1e-7),
            )
            nfev += int(res.nfev)
            if np.isfinite(res.fun) and float(res.fun) < best_nll:
                best_nll = float(res.fun)
                best_x = res.x.copy()
        except Exception:  # noqa: BLE001
            continue

    nll, sse_pw, rho_final, beta = gls_lin_fit(
        t, y, *best_x, rho=None, n_iter=n_iter_rho, allow_inside=allow_inside
    )
    assert beta is not None
    diag = residual_diagnostics(t, y, *best_x, beta, rho_pw=rho_final, allow_inside=allow_inside)
    return GLSFitResult(
        theta=best_x,
        beta=beta,
        nll=nll,
        sse_pw=sse_pw,
        sse_raw=diag["sse_raw"],
        rho=rho_final,
        r2_raw=diag["r2_raw"],
        r2_pw=diag["r2_pw"],
        n=n,
        nfev=nfev,
        seconds=res_2step.seconds + (time.perf_counter() - t0),
        method="conc_fgls",
        diagnostics=diag,
    )


def fit_gls_pair(
    t: np.ndarray,
    y: np.ndarray,
    lo: np.ndarray | None = None,
    hi: np.ndarray | None = None,
    *,
    allow_inside: bool = True,
    n_tc: int = 28,
    n_m: int = 10,
    n_w: int = 14,
    topk: int = 5,
    n_random: int = 4,
    n_iter_rho: int = 2,
    stage2_max_nfev: int = 160,
    stage3_topk: int = 3,
    stage3_max_nfev: int = 180,
    stage4_maxiter: int = 120,
    stage4_nstarts: int = 3,
    ols_init: GLSFitResult | None = None,
    seed: int = 0,
) -> tuple[GLSFitResult, GLSFitResult]:
    """Fit both ``fgls_2step`` and ``conc_fgls`` in one pass, sharing Stages 1-3.

    Bit-identical to calling ``fit_gls(..., mode='fgls_2step')`` and
    ``fit_gls(..., mode='conc_fgls')`` separately, while cutting compute ~2x.
    """
    n = len(y)
    if lo is None or hi is None:
        lo, hi = v2_search_bounds(n)
    lo = np.asarray(lo, dtype=np.float64)
    hi = np.asarray(hi, dtype=np.float64)

    ols_res = ols_init if ols_init is not None else fit_ols(
        t,
        y,
        lo,
        hi,
        allow_inside=allow_inside,
        n_tc=n_tc,
        n_m=n_m,
        n_w=n_w,
        topk=topk,
        n_random=n_random,
        seed=seed,
    )
    res_2step, trf_candidates, nfev = _run_fgls_stages_1_to_3(
        t,
        y,
        lo,
        hi,
        ols_res,
        allow_inside=allow_inside,
        n_tc=n_tc,
        n_m=n_m,
        n_w=n_w,
        topk=topk,
        n_random=n_random,
        stage2_max_nfev=stage2_max_nfev,
        stage3_topk=stage3_topk,
        stage3_max_nfev=stage3_max_nfev,
        seed=seed,
    )
    res_conc = _run_conc_stage_4(
        t,
        y,
        lo,
        hi,
        ols_res,
        res_2step,
        trf_candidates,
        nfev,
        allow_inside=allow_inside,
        n_iter_rho=n_iter_rho,
        stage4_maxiter=stage4_maxiter,
        stage4_nstarts=stage4_nstarts,
    )
    return res_2step, res_conc


def fit_gls(
    t: np.ndarray,
    y: np.ndarray,
    lo: np.ndarray | None = None,
    hi: np.ndarray | None = None,
    *,
    mode: str = "conc_fgls",
    allow_inside: bool = True,
    n_tc: int = 28,
    n_m: int = 10,
    n_w: int = 14,
    topk: int = 5,
    n_random: int = 4,
    n_iter_rho: int = 2,
    stage2_max_nfev: int = 160,
    stage3_topk: int = 3,
    stage3_max_nfev: int = 180,
    stage4_maxiter: int = 120,
    stage4_nstarts: int = 3,
    ols_init: GLSFitResult | None = None,
    seed: int = 0,
) -> GLSFitResult:
    """Fit LPPLS via Prais-Winsten AR(1)-GLS under exact LPPLS_BOX=v2 bounds.

    Modes:
      - ``fgls_2step``: Two-stage iterated Prais-Winsten FGLS. Uses OLS residual
        rho_0 for a batched PW grid + TRF optimization, updates rho_1 from the
        resulting raw residuals, and runs a final TRF polish at rho_1.
      - ``conc_fgls``: Starts from the ``fgls_2step`` candidates (plus OLS) and
        polishes directly on the exact concentrated Gaussian NLL
        ``(n/2)*ln(SSE_PW/n) - (1/2)*ln(1 - rho^2)`` with iterated PW rho(theta).
    """
    if mode not in {"fgls_2step", "conc_fgls"}:
        raise ValueError(f"Unsupported GLS mode: {mode!r}")

    n = len(y)
    if lo is None or hi is None:
        lo, hi = v2_search_bounds(n)
    lo = np.asarray(lo, dtype=np.float64)
    hi = np.asarray(hi, dtype=np.float64)

    ols_res = ols_init if ols_init is not None else fit_ols(
        t,
        y,
        lo,
        hi,
        allow_inside=allow_inside,
        n_tc=n_tc,
        n_m=n_m,
        n_w=n_w,
        topk=topk,
        n_random=n_random,
        seed=seed,
    )
    res_2step, trf_candidates, nfev = _run_fgls_stages_1_to_3(
        t,
        y,
        lo,
        hi,
        ols_res,
        allow_inside=allow_inside,
        n_tc=n_tc,
        n_m=n_m,
        n_w=n_w,
        topk=topk,
        n_random=n_random,
        stage2_max_nfev=stage2_max_nfev,
        stage3_topk=stage3_topk,
        stage3_max_nfev=stage3_max_nfev,
        seed=seed,
    )
    if mode == "fgls_2step":
        return res_2step
    return _run_conc_stage_4(
        t,
        y,
        lo,
        hi,
        ols_res,
        res_2step,
        trf_candidates,
        nfev,
        allow_inside=allow_inside,
        n_iter_rho=n_iter_rho,
        stage4_maxiter=stage4_maxiter,
        stage4_nstarts=stage4_nstarts,
    )


# ---------------------------------------------------------------------------
# Whitened F2: Profile t_c Range on GLS Concentrated NLL (or OLS Baseline)
# ---------------------------------------------------------------------------


def extract_contiguous_interval(
    tc_grid: np.ndarray,
    profile_delta: np.ndarray,
    threshold: float,
    *,
    anchor_tc: float | None = None,
) -> tuple[float, float, bool, bool, int]:
    """Extract contiguous interval containing anchor where profile_delta <= threshold.

    Uses linear interpolation at crossing segments. Returns
    ``(lo_tc, hi_tc, hits_left_bound, hits_right_bound, n_segments_below)``.
    """
    grid = np.asarray(tc_grid, dtype=np.float64)
    delta = np.asarray(profile_delta, dtype=np.float64)
    m = len(grid)
    below = np.isfinite(delta) & (delta <= threshold)
    if not below.any():
        j = int(np.nanargmin(delta))
        return float(grid[j]), float(grid[j]), j == 0, j == m - 1, 0

    # Find contiguous True runs
    runs: list[tuple[int, int]] = []
    i = 0
    while i < m:
        if below[i]:
            j = i
            while j + 1 < m and below[j + 1]:
                j += 1
            runs.append((i, j))
            i = j + 1
        else:
            i += 1

    # Pick the run containing anchor_tc (or nearest to anchor_tc / global min)
    if anchor_tc is not None and np.isfinite(anchor_tc):
        anchor_idx = int(np.argmin(np.abs(grid - anchor_tc)))
    else:
        anchor_idx = int(np.nanargmin(delta))

    chosen = None
    for a, b in runs:
        if a <= anchor_idx <= b:
            chosen = (a, b)
            break
    if chosen is None:
        # Anchor itself wasn't below threshold (can happen if anchor != grid min); fall back to global min run
        min_idx = int(np.nanargmin(delta))
        for a, b in runs:
            if a <= min_idx <= b:
                chosen = (a, b)
                break
        if chosen is None:
            chosen = runs[0]

    a, b = chosen
    hits_left = a == 0
    hits_right = b == m - 1

    if hits_left:
        lo_tc = float(grid[0])
    else:
        d0, d1 = float(delta[a - 1]), float(delta[a])
        t0, t1 = float(grid[a - 1]), float(grid[a])
        if np.isfinite(d0) and d0 > d1:
            frac = (d0 - threshold) / (d0 - d1)
            lo_tc = t0 + float(np.clip(frac, 0.0, 1.0)) * (t1 - t0)
        else:
            lo_tc = t1

    if hits_right:
        hi_tc = float(grid[-1])
    else:
        d0, d1 = float(delta[b]), float(delta[b + 1])
        t0, t1 = float(grid[b]), float(grid[b + 1])
        if np.isfinite(d1) and d1 > d0:
            frac = (threshold - d0) / (d1 - d0)
            hi_tc = t0 + float(np.clip(frac, 0.0, 1.0)) * (t1 - t0)
        else:
            hi_tc = t0

    return float(lo_tc), float(hi_tc), hits_left, hits_right, len(runs)


def compute_tc_profile(
    t: np.ndarray,
    y: np.ndarray,
    *,
    grid_mode: str = "fut",
    obj_mode: str = "gls_conc",
    n_tc: int = 33,
    n_m: int = 8,
    n_w: int = 10,
    m_bounds: tuple[float, float] = (0.1, 0.9),
    w_bounds: tuple[float, float] = (6.0, 13.0),
    rho_fixed: float | None = None,
    n_iter_rho: int = 2,
    polish_mw: bool = True,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute profile objective & rho over a t_c grid.

    Grid modes:
      - ``ext``: ``[t2 - 0.2*dt, t2 + 0.6*dt]`` (allows inside-sample t_c)
      - ``fut``: ``[t2 + 0.5, t2 + 0.6*dt]`` (strictly future t_c > t2)
      - ``fut_wide``: ``[t2 + 1.0, t2 + 1.0*dt]`` (wide future diagnostic grid)

    Objective modes:
      - ``gls_conc``: concentrated Gaussian NLL with iterated PW rho(tc, m, w)
      - ``gls_fixed``: PW Gaussian NLL at fixed ``rho_fixed`` (estimated from OLS if None)
      - ``ols``: Gaussian NLL under i.i.d. OLS ``(n/2)*ln(SSE_OLS/n)``
    """
    n = len(y)
    dt = float(n - 1)
    if grid_mode == "ext":
        tc_grid = np.linspace(dt - 0.2 * dt, dt + 0.6 * dt, n_tc)
        allow_in = True
    elif grid_mode == "fut":
        tc_grid = np.linspace(dt + 0.5, dt + 0.6 * dt, n_tc)
        allow_in = False
    elif grid_mode == "fut_wide":
        tc_grid = np.linspace(dt + 1.0, dt + 1.0 * dt, n_tc)
        allow_in = False
    else:
        raise ValueError(f"Unsupported grid_mode: {grid_mode!r}")

    ms = np.linspace(m_bounds[0], m_bounds[1], n_m)
    ws = np.linspace(w_bounds[0], w_bounds[1], n_w)

    # Determine coarse-grid whitening rho
    if obj_mode == "ols":
        rho_coarse = 0.0
    elif rho_fixed is not None:
        rho_coarse = float(np.clip(rho_fixed, -RHO_CLIP, RHO_CLIP))
    else:
        # Fast OLS grid optimum to get reasonable coarse whitening rho
        g0 = grid_profile_pw(t, y, tc_grid[::2], ms, ws, rho=0.0, allow_inside=allow_in)
        i0, j0, l0 = np.unravel_index(int(np.argmin(g0)), g0.shape)
        X0 = design(t, float(tc_grid[::2][i0]), float(ms[j0]), float(ws[l0]), allow_inside=allow_in)
        if X0 is not None:
            b0, *_ = np.linalg.lstsq(X0, y, rcond=None)
            rho_coarse = estimate_ar1_rho(y - X0 @ b0)
        else:
            rho_coarse = 0.0

    # Vectorized coarse 3D grid evaluation at rho_coarse
    sse_grid = grid_profile_pw(t, y, tc_grid, ms, ws, rho=rho_coarse, allow_inside=allow_in)

    prof_obj = np.full(n_tc, np.inf, dtype=np.float64)
    prof_rho = np.full(n_tc, rho_coarse, dtype=np.float64)
    mw_bounds = [m_bounds, w_bounds]

    for i, tc in enumerate(tc_grid):
        sl = sse_grid[i]
        flat = sl.ravel()
        top_idx = np.argsort(flat)[:2]
        cand_mws = [np.unravel_index(int(k), sl.shape) for k in top_idx if np.isfinite(flat[k])]
        if not cand_mws:
            continue

        best_val = float("inf")
        best_r = rho_coarse
        best_mw = (float(ms[cand_mws[0][0]]), float(ws[cand_mws[0][1]]))

        for j, l_ in cand_mws:
            m0, w0 = float(ms[j]), float(ws[l_])
            if obj_mode == "ols":
                val = concentrated_nll(float(sl[j, l_]), 0.0, n)
                r_cur = 0.0
            elif obj_mode == "gls_fixed":
                val = concentrated_nll(float(sl[j, l_]), rho_coarse, n)
                r_cur = rho_coarse
            else:
                val, _, r_cur, _ = gls_lin_fit(
                    t, y, float(tc), m0, w0, rho=None, n_iter=n_iter_rho, allow_inside=allow_in
                )
            if val < best_val:
                best_val = val
                best_r = r_cur
                best_mw = (m0, w0)

        if polish_mw and np.isfinite(best_val):
            tc_val = float(tc)
            if obj_mode == "ols":
                def _fn(mw: np.ndarray, _tc: float = tc_val) -> float:
                    s, _ = core.lin_fit(t, y, _tc, float(mw[0]), float(mw[1])) if allow_in == core.ALLOW_INSIDE else (
                        gls_lin_fit(t, y, _tc, float(mw[0]), float(mw[1]), rho=0.0, allow_inside=allow_in)[1],
                        None,
                    )
                    return concentrated_nll(s, 0.0, n)
            elif obj_mode == "gls_fixed":
                def _fn(mw: np.ndarray, _tc: float = tc_val) -> float:
                    return gls_lin_fit(t, y, _tc, float(mw[0]), float(mw[1]), rho=rho_coarse, allow_inside=allow_in)[0]
            else:
                def _fn(mw: np.ndarray, _tc: float = tc_val) -> float:
                    return gls_lin_fit(
                        t, y, _tc, float(mw[0]), float(mw[1]), rho=None, n_iter=n_iter_rho, allow_inside=allow_in
                    )[0]

            try:
                res = minimize(
                    _fn,
                    np.array(best_mw, dtype=np.float64),
                    method="L-BFGS-B",
                    bounds=mw_bounds,
                    options=dict(maxiter=45, ftol=1e-9),
                )
                if np.isfinite(res.fun) and float(res.fun) < best_val:
                    best_val = float(res.fun)
                    if obj_mode == "gls_conc":
                        _, _, best_r, _ = gls_lin_fit(
                            t, y, float(tc), float(res.x[0]), float(res.x[1]),
                            rho=None, n_iter=n_iter_rho, allow_inside=allow_in,
                        )
            except Exception:  # noqa: BLE001
                pass

        prof_obj[i] = best_val
        prof_rho[i] = best_r

    return tc_grid, prof_obj, prof_rho


def gls_tc_profile_interval(
    t: np.ndarray,
    y: np.ndarray,
    threshold: float,
    *,
    grid_mode: str = "fut",
    obj_mode: str = "gls_conc",
    anchor_tc: float | None = None,
    n_tc: int = 33,
    n_m: int = 8,
    n_w: int = 10,
    rho_fixed: float | None = None,
    n_iter_rho: int = 2,
    polish_mw: bool = True,
) -> ProfileIntervalResult:
    """Compute Whitened F2 (or OLS F2) profile curve and contiguous t_c range."""
    tc_grid, prof_obj, prof_rho = compute_tc_profile(
        t,
        y,
        grid_mode=grid_mode,
        obj_mode=obj_mode,
        n_tc=n_tc,
        n_m=n_m,
        n_w=n_w,
        rho_fixed=rho_fixed,
        n_iter_rho=n_iter_rho,
        polish_mw=polish_mw,
    )
    finite = np.isfinite(prof_obj)
    if not finite.any():
        dt = float(len(y) - 1)
        return ProfileIntervalResult(
            mode=f"{obj_mode}:{grid_mode}",
            tc_grid=tc_grid,
            profile_obj=prof_obj,
            profile_delta=np.full_like(prof_obj, np.inf),
            profile_rho=prof_rho,
            tc_min=float("nan"),
            obj_min=float("inf"),
            rho_at_min=float("nan"),
            anchor_tc=float("nan"),
            threshold=float(threshold),
            lo_tc=float(tc_grid[0]),
            hi_tc=float(tc_grid[-1]),
            width=float(tc_grid[-1] - tc_grid[0]),
            width_frac=float((tc_grid[-1] - tc_grid[0]) / dt),
            hits_left_bound=True,
            hits_right_bound=True,
            n_segments_below=0,
        )

    min_idx = int(np.nanargmin(prof_obj))
    obj_min = float(prof_obj[min_idx])
    tc_min = float(tc_grid[min_idx])
    rho_min = float(prof_rho[min_idx])
    delta = prof_obj - obj_min
    use_anchor = tc_min if anchor_tc is None or not np.isfinite(anchor_tc) else float(anchor_tc)

    lo_tc, hi_tc, h_left, h_right, n_segs = extract_contiguous_interval(
        tc_grid, delta, threshold, anchor_tc=use_anchor
    )
    width = float(max(0.0, hi_tc - lo_tc))
    dt = float(len(y) - 1)
    return ProfileIntervalResult(
        mode=f"{obj_mode}:{grid_mode}",
        tc_grid=tc_grid,
        profile_obj=prof_obj,
        profile_delta=delta,
        profile_rho=prof_rho,
        tc_min=tc_min,
        obj_min=obj_min,
        rho_at_min=rho_min,
        anchor_tc=use_anchor,
        threshold=float(threshold),
        lo_tc=lo_tc,
        hi_tc=hi_tc,
        width=width,
        width_frac=float(width / dt),
        hits_left_bound=h_left,
        hits_right_bound=h_right,
        n_segments_below=n_segs,
    )
