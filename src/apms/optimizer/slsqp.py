"""Analytical-Jacobian SciPy SLSQP portfolio optimizer with warm starts and safe fallback."""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np
from scipy.optimize import minimize

from apms.compliance.risk_profile import ClientMandate
from apms.market.universe import (
    ASSET_CODES,
    ASSET_UNIVERSE,
    DURATIONS,
    EQUITY_MASK,
)

_N_ASSETS = len(ASSET_UNIVERSE)
_ONES = np.ones(_N_ASSETS, dtype=np.float64)
_NEG_EQUITY_MASK = -EQUITY_MASK
_NEG_DURATIONS = -DURATIONS
_CASH_IDX = ASSET_CODES.index("TBILL_CASH")


@dataclass(frozen=True, slots=True)
class OptimizationResult:
    """Output from analytical-Jacobian SLSQP optimization or deterministic fallback."""

    weights: dict[str, float]
    weights_array: np.ndarray
    used_fallback: bool
    solver_success: bool
    iterations: int
    solve_ms: float
    objective_value: float


def compute_asset_bounds(
    mandate: ClientMandate,
    *,
    safety_margin: float = 0.0025,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute per-asset (lower, upper) bounds enforcing mandate exclusions and floors."""
    restricted = set(mandate.restricted_tickers)
    lo = np.zeros(_N_ASSETS, dtype=np.float64)
    eff_max = max(0.05, mandate.max_single - safety_margin)
    hi = np.full(_N_ASSETS, eff_max, dtype=np.float64)

    for idx, spec in enumerate(ASSET_UNIVERSE):
        if spec.code in restricted:
            lo[idx] = 0.0
            hi[idx] = 0.0
            continue
        if spec.is_hy and not mandate.allow_hy:
            lo[idx] = 0.0
            hi[idx] = 0.0
            continue
        if mandate.esg_only and not spec.esg_eligible:
            lo[idx] = 0.0
            hi[idx] = 0.0
            continue
        if idx == _CASH_IDX:
            lo[idx] = min(mandate.min_cash + min(0.002, safety_margin), eff_max)
            hi[idx] = max(lo[idx], eff_max)

    return lo, hi


def safe_fallback_weights(mandate: ClientMandate) -> np.ndarray:
    """Construct a deterministic feasible defensive allocation (Cash + low-duration FI/Alts)."""
    lo, hi = compute_asset_bounds(mandate)
    w = lo.copy()
    remaining = 1.0 - float(np.sum(w))

    # Prefer TBILL_CASH first, then eligible non-equity, non-HY assets sorted by duration ascending
    candidates = [
        idx
        for idx, spec in enumerate(ASSET_UNIVERSE)
        if not spec.is_equity and not spec.is_hy and hi[idx] > lo[idx]
    ]
    candidates.sort(key=lambda i: (0 if i == _CASH_IDX else 1, ASSET_UNIVERSE[i].duration))

    for idx in candidates:
        if remaining <= 1e-12:
            break
        room = max(0.0, hi[idx] - w[idx])
        add = min(room, remaining)
        w[idx] += add
        remaining -= add

    if remaining > 1e-9:
        # Fill any residual with remaining eligible assets if tight restrictions applied
        for idx in range(_N_ASSETS):
            if remaining <= 1e-12:
                break
            room = max(0.0, hi[idx] - w[idx])
            add = min(room, remaining)
            w[idx] += add
            remaining -= add

    return w


def _is_feasible(
    w: np.ndarray,
    mandate: ClientMandate,
    lo: np.ndarray,
    hi: np.ndarray,
    *,
    tol: float = 1e-5,
) -> bool:
    if not np.all(np.isfinite(w)):
        return False
    if abs(float(np.sum(w)) - 1.0) > tol:
        return False
    if np.any(w < lo - tol) or np.any(w > hi + tol):
        return False
    if float(EQUITY_MASK @ w) > mandate.max_equity + tol:
        return False
    if float(DURATIONS @ w) > mandate.max_fi_duration + tol:
        return False
    return True


def _prepare_warm_start(
    w_prev: np.ndarray | None,
    mandate: ClientMandate,
    lo: np.ndarray,
    hi: np.ndarray,
) -> np.ndarray:
    if w_prev is None or w_prev.shape != (_N_ASSETS,) or not np.all(np.isfinite(w_prev)):
        return safe_fallback_weights(mandate)
    clipped = np.clip(w_prev.astype(np.float64), lo, hi)
    total = float(np.sum(clipped))
    if total <= 1e-6 or not _is_feasible(clipped / total, mandate, lo, hi, tol=1e-2):
        return safe_fallback_weights(mandate)
    return clipped


def optimize_portfolio(
    mandate: ClientMandate,
    *,
    mu: np.ndarray,
    cov: np.ndarray,
    w_prev: np.ndarray | None = None,
    ftol: float = 1e-7,
    maxiter: int = 60,
) -> OptimizationResult:
    """Solve mean-variance QP with analytical Jacobians and deterministic safe fallback."""
    t0 = time.perf_counter()
    mu_arr = np.asarray(mu, dtype=np.float64)
    cov_arr = 0.5 * (np.asarray(cov, dtype=np.float64) + np.asarray(cov, dtype=np.float64).T)
    lam = float(mandate.risk_aversion)

    lo, hi = compute_asset_bounds(mandate)
    bounds = list(zip(lo.tolist(), hi.tolist(), strict=True))
    w0 = _prepare_warm_start(w_prev, mandate, lo, hi)

    def objective_and_grad(w: np.ndarray) -> tuple[float, np.ndarray]:
        cov_w = cov_arr @ w
        val = 0.5 * lam * float(w @ cov_w) - float(mu_arr @ w)
        grad = lam * cov_w - mu_arr
        return val, grad

    eff_max_eq = max(0.0, mandate.max_equity - 0.0025)
    eff_max_dur = max(0.25, mandate.max_fi_duration - 0.02)

    constraints = (
        {
            "type": "eq",
            "fun": lambda w: float(np.sum(w)) - 1.0,
            "jac": lambda w: _ONES,
        },
        {
            "type": "ineq",
            "fun": lambda w: eff_max_eq - float(EQUITY_MASK @ w),
            "jac": lambda w: _NEG_EQUITY_MASK,
        },
        {
            "type": "ineq",
            "fun": lambda w: eff_max_dur - float(DURATIONS @ w),
            "jac": lambda w: _NEG_DURATIONS,
        },
    )

    res = minimize(
        objective_and_grad,
        w0,
        method="SLSQP",
        jac=True,
        bounds=bounds,
        constraints=constraints,
        options={"ftol": ftol, "maxiter": maxiter, "disp": False},
    )

    candidate = np.where(np.abs(res.x) < 1e-10, 0.0, res.x)
    used_fallback = False
    if not res.success or not _is_feasible(candidate, mandate, lo, hi, tol=1e-5):
        candidate = safe_fallback_weights(mandate)
        used_fallback = True
    else:
        # Clean tiny boundary rounding within 1e-5 while keeping exact sum=1.0
        candidate = np.clip(candidate, lo, hi)
        s = float(np.sum(candidate))
        if abs(s - 1.0) > 1e-9:
            candidate = candidate / s
        if not _is_feasible(candidate, mandate, lo, hi, tol=1e-5):
            candidate = safe_fallback_weights(mandate)
            used_fallback = True

    obj_val, _ = objective_and_grad(candidate)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    weights_dict = {code: float(candidate[i]) for i, code in enumerate(ASSET_CODES)}

    return OptimizationResult(
        weights=weights_dict,
        weights_array=candidate,
        used_fallback=used_fallback,
        solver_success=bool(res.success),
        iterations=int(getattr(res, "nit", 0)),
        solve_ms=elapsed_ms,
        objective_value=float(obj_val),
    )
