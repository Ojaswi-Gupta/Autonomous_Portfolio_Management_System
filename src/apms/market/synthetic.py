"""Deterministic regime-switching correlated GBM simulator and out-of-sample CSV loader."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from apms.market.scenarios import (
    InvalidMarketDataError,
    inject_default_stress_schedule,
    sanitize_market_prices,
)
from apms.market.universe import (
    ASSET_CODES,
    ASSET_UNIVERSE,
    PROXY_TO_CODE,
    base_correlation_matrix,
)

# Regime-level return tilts (annualized) and volatility multipliers
_REGIME_PARAMS: dict[str, tuple[float, float, float]] = {
    # regime: (equity_tilt, fi_tilt, vol_multiplier)
    "EXPANSION": (0.03, 0.005, 0.90),
    "RATE_HIKE": (-0.04, -0.045, 1.25),
    "RISK_OFF": (-0.14, 0.035, 1.55),
    "STAGFLATION": (-0.07, -0.030, 1.35),
    "RECOVERY": (0.06, 0.015, 1.05),
}

_REGIME_ORDER = ("EXPANSION", "RATE_HIKE", "RISK_OFF", "STAGFLATION", "RECOVERY")


def _build_regime_schedule(days: int, rng: np.random.Generator) -> list[str]:
    """Generate a deterministic multi-regime sequence across the horizon."""
    # Transition probabilities keep regimes persistent (mean ~45 trading days)
    stay_prob = 0.978
    regimes: list[str] = []
    current_idx = 0
    for day_idx in range(days):
        if day_idx > 0 and rng.random() > stay_prob:
            current_idx = (current_idx + int(rng.integers(1, len(_REGIME_ORDER)))) % len(
                _REGIME_ORDER
            )
        regimes.append(_REGIME_ORDER[current_idx])
    return regimes


def generate_synthetic_market(
    *,
    seed: int = 42,
    days: int = 504,
    start_date: date = date(2024, 1, 2),
    inject_shocks: bool = False,
) -> pd.DataFrame:
    """Generate deterministic Cholesky-correlated regime-switching GBM prices for 12 assets."""
    if days < 2:
        raise ValueError(f"days must be >= 2, got {days}")

    rng = np.random.default_rng(seed)
    trade_dates = pd.bdate_range(start=start_date, periods=days).date
    regimes = _build_regime_schedule(days, rng)

    n_assets = len(ASSET_UNIVERSE)
    corr = base_correlation_matrix()
    chol = np.linalg.cholesky(corr)

    base_mu = np.array([a.base_annual_return for a in ASSET_UNIVERSE], dtype=np.float64)
    base_sigma = np.array([a.base_annual_vol for a in ASSET_UNIVERSE], dtype=np.float64)
    eq_flags = np.array([1.0 if a.is_equity or a.is_hy else 0.0 for a in ASSET_UNIVERSE])
    fi_flags = np.array([1.0 if a.asset_class == "FI" else 0.0 for a in ASSET_UNIVERSE])

    prices = np.zeros((days, n_assets), dtype=np.float64)
    returns = np.zeros((days, n_assets), dtype=np.float64)
    prices[0] = np.array([a.init_price for a in ASSET_UNIVERSE], dtype=np.float64)

    dt = 1.0 / 252.0
    sqrt_dt = np.sqrt(dt)

    for t in range(1, days):
        eq_tilt, fi_tilt, vol_mult = _REGIME_PARAMS[regimes[t]]
        mu_t = base_mu + eq_tilt * eq_flags + fi_tilt * fi_flags
        sigma_t = base_sigma * vol_mult
        z = rng.standard_normal(n_assets)
        eps = chol @ z
        log_ret = (mu_t - 0.5 * (sigma_t**2)) * dt + sigma_t * sqrt_dt * eps
        prices[t] = prices[t - 1] * np.exp(log_ret)
        returns[t] = prices[t] / prices[t - 1] - 1.0

    rows: list[dict[str, object]] = []
    for t in range(days):
        t_date = trade_dates[t]
        regime = regimes[t]
        for j, asset_code in enumerate(ASSET_CODES):
            rows.append(
                {
                    "trading_day": t + 1,
                    "trade_date": t_date,
                    "asset_code": asset_code,
                    "close_price": float(prices[t, j]),
                    "daily_return": float(returns[t, j]),
                    "regime_label": regime,
                    "is_stale": False,
                    "source": f"synthetic:seed={seed}",
                }
            )

    df = pd.DataFrame(rows)
    if inject_shocks:
        df = inject_default_stress_schedule(df)
    return df


def load_prices_from_csv(
    csv_path: str | Path,
    *,
    max_days: int | None = None,
) -> pd.DataFrame:
    """Ingest out-of-sample wide or long CSV prices and sanitize missing/corrupt observations."""
    path = Path(csv_path)
    if not path.exists():
        raise FileNotFoundError(f"CSV file not found: {path}")

    raw = pd.read_csv(path)
    if raw.empty:
        raise InvalidMarketDataError(f"CSV file is empty: {path}")

    cols = set(raw.columns)
    if {"asset_code", "close_price"}.issubset(cols):
        df = raw.copy()
        if "trade_date" in df.columns:
            df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.date
        else:
            df["trade_date"] = date(2024, 1, 2)
        if "trading_day" not in df.columns:
            unique_dates = sorted(df["trade_date"].unique())
            date_map = {d: idx + 1 for idx, d in enumerate(unique_dates)}
            df["trading_day"] = df["trade_date"].map(date_map)
        df["source"] = df.get("source", f"csv:{path.name}")
    else:
        # Wide format: date column + asset columns (either APMS codes or proxy tickers)
        date_col = "trade_date" if "trade_date" in cols else raw.columns[0]
        raw = raw.rename(columns={date_col: "trade_date", **PROXY_TO_CODE})
        raw["trade_date"] = pd.to_datetime(raw["trade_date"]).dt.date
        raw = raw.sort_values("trade_date").reset_index(drop=True)
        raw["trading_day"] = np.arange(1, len(raw) + 1)

        asset_cols = [c for c in ASSET_CODES if c in raw.columns]
        if not asset_cols:
            raise InvalidMarketDataError(
                f"CSV {path} contains neither long-form columns nor known asset columns."
            )

        df = raw.melt(
            id_vars=["trading_day", "trade_date"],
            value_vars=asset_cols,
            var_name="asset_code",
            value_name="close_price",
        )
        df["source"] = f"csv:{path.name}"

    if max_days is not None:
        df = df[df["trading_day"] <= max_days].copy()

    return sanitize_market_prices(df)
