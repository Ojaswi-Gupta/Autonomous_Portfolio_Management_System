"""Multi-asset universe, synthetic GBM, stress scenarios, yfinance fallback, and analytics."""

from apms.market.analytics import estimate_market_inputs, ledoit_wolf_shrinkage_cov
from apms.market.fetcher import fetch_market_prices_with_fallback
from apms.market.scenarios import (
    InvalidMarketDataError,
    StressScenario,
    inject_default_stress_schedule,
    inject_stress_scenario,
    sanitize_market_prices,
)
from apms.market.synthetic import generate_synthetic_market, load_prices_from_csv
from apms.market.universe import (
    ASSET_BY_CODE,
    ASSET_CODES,
    ASSET_UNIVERSE,
    DURATIONS,
    EQUITY_MASK,
    ESG_MASK,
    HY_MASK,
    PROXY_TO_CODE,
    AssetSpec,
    base_correlation_matrix,
)

__all__ = [
    "ASSET_BY_CODE",
    "ASSET_CODES",
    "ASSET_UNIVERSE",
    "AssetSpec",
    "DURATIONS",
    "EQUITY_MASK",
    "ESG_MASK",
    "HY_MASK",
    "InvalidMarketDataError",
    "PROXY_TO_CODE",
    "StressScenario",
    "base_correlation_matrix",
    "estimate_market_inputs",
    "fetch_market_prices_with_fallback",
    "generate_synthetic_market",
    "inject_default_stress_schedule",
    "inject_stress_scenario",
    "ledoit_wolf_shrinkage_cov",
    "load_prices_from_csv",
    "sanitize_market_prices",
]
