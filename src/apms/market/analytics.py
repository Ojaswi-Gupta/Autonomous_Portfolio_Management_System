"""Ledoit-Wolf optimal shrinkage covariance and regime-tilted return estimation."""

from __future__ import annotations

import numpy as np

from apms.market.universe import ASSET_UNIVERSE

_MACRO_RETURN_TILTS: dict[str, tuple[float, float]] = {
    # macro_regime: (equity_tilt, fi_tilt)
    "EXPANSION": (0.025, 0.000),
    "RATE_HIKE": (-0.030, -0.025),
    "RISK_OFF": (-0.075, 0.020),
    "STAGFLATION": (-0.045, -0.020),
    "RECOVERY": (0.040, 0.010),
    "NORMAL": (0.000, 0.000),
}


def ledoit_wolf_shrinkage_cov(returns: np.ndarray) -> np.ndarray:
    """Compute Ledoit-Wolf shrinkage toward the diagonal variance matrix.

    Guarantees a symmetric positive-definite (SPD) matrix even when T < N.
    """
    x = np.asarray(returns, dtype=np.float64)
    if x.ndim != 2:
        raise ValueError(f"Expected 2D returns matrix (T, N), got shape {x.shape}")

    t_obs, n_assets = x.shape
    if t_obs < 2:
        base_vars = np.array([(a.base_annual_vol**2) / 252.0 for a in ASSET_UNIVERSE])
        return np.diag(base_vars[:n_assets])

    x_centered = x - np.mean(x, axis=0, keepdims=True)
    sample_cov = (x_centered.T @ x_centered) / float(t_obs)

    # Diagonal target F = diag(sample_cov)
    target = np.diag(np.diag(sample_cov))

    # Estimate optimal shrinkage intensity delta* in [0, 1]
    x2 = x_centered**2
    phi_mat = (x2.T @ x2) / float(t_obs) - (sample_cov**2)
    phi = float(np.sum(phi_mat))
    gamma = float(np.sum((sample_cov - target) ** 2))

    if gamma <= 1e-16:
        shrinkage = 1.0
    else:
        kappa = phi / gamma
        shrinkage = float(np.clip(kappa / float(t_obs), 0.0, 1.0))

    shrunk = shrinkage * target + (1.0 - shrinkage) * sample_cov
    # Numerical SPD floor (1e-8 daily variance)
    shrunk = 0.5 * (shrunk + shrunk.T) + np.eye(n_assets) * 1e-8
    return shrunk


def estimate_market_inputs(
    returns_window: np.ndarray,
    *,
    macro_regime: str = "NORMAL",
    shrink_to_prior: float = 0.60,
) -> tuple[np.ndarray, np.ndarray]:
    """Return annualized (mu, cov) from trailing daily returns and macro regime priors."""
    x = np.asarray(returns_window, dtype=np.float64)
    n_assets = x.shape[1] if x.ndim == 2 and x.shape[0] > 0 else len(ASSET_UNIVERSE)

    daily_cov = ledoit_wolf_shrinkage_cov(x)
    annual_cov = daily_cov * 252.0

    prior_mu = np.array([a.base_annual_return for a in ASSET_UNIVERSE[:n_assets]], dtype=np.float64)
    eq_tilt, fi_tilt = _MACRO_RETURN_TILTS.get(macro_regime, (0.0, 0.0))
    eq_flags = np.array([1.0 if a.is_equity or a.is_hy else 0.0 for a in ASSET_UNIVERSE[:n_assets]])
    fi_flags = np.array([1.0 if a.asset_class == "FI" else 0.0 for a in ASSET_UNIVERSE[:n_assets]])
    tilted_prior = prior_mu + eq_tilt * eq_flags + fi_tilt * fi_flags

    if x.shape[0] >= 5:
        sample_annual_mu = np.clip(np.mean(x, axis=0) * 252.0, -0.35, 0.35)
        mu = shrink_to_prior * tilted_prior + (1.0 - shrink_to_prior) * sample_annual_mu
    else:
        mu = tilted_prior

    return mu, annual_cov
