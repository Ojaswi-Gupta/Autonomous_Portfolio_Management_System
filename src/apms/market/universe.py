"""12-asset multi-asset universe, metadata, transaction cost specs, and SPD correlation matrix."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np

AssetClass = Literal["FI", "HY", "EQUITY", "ALTERNATIVE", "CASH"]


@dataclass(frozen=True, slots=True)
class AssetSpec:
    """Static domain and risk metadata for a tradeable asset in the APMS universe."""

    code: str
    name: str
    proxy_ticker: str
    duration: float
    asset_class: AssetClass
    is_equity: bool
    is_hy: bool
    esg_eligible: bool
    init_price: float
    base_annual_return: float
    base_annual_vol: float
    slippage_bps: float
    brokerage_bps: float
    min_trade_notional: float = 100.0


ASSET_UNIVERSE: tuple[AssetSpec, ...] = (
    AssetSpec(
        code="GSEC",
        name="Sovereign G-Sec",
        proxy_ticker="IEF",
        duration=7.5,
        asset_class="FI",
        is_equity=False,
        is_hy=False,
        esg_eligible=True,
        init_price=100.0,
        base_annual_return=0.042,
        base_annual_vol=0.065,
        slippage_bps=3.0,
        brokerage_bps=1.0,
    ),
    AssetSpec(
        code="AAA_BOND",
        name="AAA Corporate Bond",
        proxy_ticker="LQD",
        duration=5.2,
        asset_class="FI",
        is_equity=False,
        is_hy=False,
        esg_eligible=True,
        init_price=105.0,
        base_annual_return=0.048,
        base_annual_vol=0.072,
        slippage_bps=5.0,
        brokerage_bps=1.0,
    ),
    AssetSpec(
        code="AA_BOND",
        name="AA Corporate Bond",
        proxy_ticker="VCIT",
        duration=4.0,
        asset_class="FI",
        is_equity=False,
        is_hy=False,
        esg_eligible=True,
        init_price=82.0,
        base_annual_return=0.052,
        base_annual_vol=0.068,
        slippage_bps=7.0,
        brokerage_bps=1.5,
    ),
    AssetSpec(
        code="HY_CREDIT",
        name="High-Yield Credit",
        proxy_ticker="HYG",
        duration=3.8,
        asset_class="HY",
        is_equity=False,
        is_hy=True,
        esg_eligible=False,
        init_price=78.0,
        base_annual_return=0.072,
        base_annual_vol=0.105,
        slippage_bps=15.0,
        brokerage_bps=2.0,
    ),
    AssetSpec(
        code="LARGE_CAP",
        name="Large-Cap Equity",
        proxy_ticker="SPY",
        duration=0.0,
        asset_class="EQUITY",
        is_equity=True,
        is_hy=False,
        esg_eligible=False,
        init_price=480.0,
        base_annual_return=0.105,
        base_annual_vol=0.165,
        slippage_bps=4.0,
        brokerage_bps=1.0,
    ),
    AssetSpec(
        code="MID_CAP",
        name="Mid-Cap Equity",
        proxy_ticker="IJH",
        duration=0.0,
        asset_class="EQUITY",
        is_equity=True,
        is_hy=False,
        esg_eligible=False,
        init_price=280.0,
        base_annual_return=0.115,
        base_annual_vol=0.195,
        slippage_bps=6.0,
        brokerage_bps=1.5,
    ),
    AssetSpec(
        code="INTL_EQ",
        name="International Equity",
        proxy_ticker="VEA",
        duration=0.0,
        asset_class="EQUITY",
        is_equity=True,
        is_hy=False,
        esg_eligible=True,
        init_price=50.0,
        base_annual_return=0.088,
        base_annual_vol=0.175,
        slippage_bps=6.0,
        brokerage_bps=1.5,
    ),
    AssetSpec(
        code="GOLD",
        name="Gold Hedge",
        proxy_ticker="GLD",
        duration=0.0,
        asset_class="ALTERNATIVE",
        is_equity=False,
        is_hy=False,
        esg_eligible=True,
        init_price=210.0,
        base_annual_return=0.062,
        base_annual_vol=0.145,
        slippage_bps=5.0,
        brokerage_bps=1.5,
    ),
    AssetSpec(
        code="REIT_INVIT",
        name="REITs / InvITs",
        proxy_ticker="VNQ",
        duration=0.0,
        asset_class="ALTERNATIVE",
        is_equity=False,
        is_hy=False,
        esg_eligible=True,
        init_price=88.0,
        base_annual_return=0.078,
        base_annual_vol=0.180,
        slippage_bps=8.0,
        brokerage_bps=2.0,
    ),
    AssetSpec(
        code="TBILL_CASH",
        name="T-Bills / Cash",
        proxy_ticker="SHV",
        duration=0.25,
        asset_class="CASH",
        is_equity=False,
        is_hy=False,
        esg_eligible=True,
        init_price=110.0,
        base_annual_return=0.043,
        base_annual_vol=0.008,
        slippage_bps=1.0,
        brokerage_bps=0.5,
    ),
    AssetSpec(
        code="ESG_EQ",
        name="ESG Equity",
        proxy_ticker="ESGU",
        duration=0.0,
        asset_class="EQUITY",
        is_equity=True,
        is_hy=False,
        esg_eligible=True,
        init_price=115.0,
        base_annual_return=0.100,
        base_annual_vol=0.160,
        slippage_bps=5.0,
        brokerage_bps=1.0,
    ),
    AssetSpec(
        code="GREEN_BOND",
        name="Green Bonds",
        proxy_ticker="BGRN",
        duration=5.8,
        asset_class="FI",
        is_equity=False,
        is_hy=False,
        esg_eligible=True,
        init_price=48.0,
        base_annual_return=0.046,
        base_annual_vol=0.062,
        slippage_bps=5.0,
        brokerage_bps=1.0,
    ),
)

ASSET_CODES: tuple[str, ...] = tuple(a.code for a in ASSET_UNIVERSE)
ASSET_BY_CODE: dict[str, AssetSpec] = {a.code: a for a in ASSET_UNIVERSE}
PROXY_TO_CODE: dict[str, str] = {a.proxy_ticker: a.code for a in ASSET_UNIVERSE}

# Vectorized masks/arrays in canonical ASSET_UNIVERSE order
EQUITY_MASK: np.ndarray = np.array([1.0 if a.is_equity else 0.0 for a in ASSET_UNIVERSE])
DURATIONS: np.ndarray = np.array([a.duration for a in ASSET_UNIVERSE], dtype=np.float64)
HY_MASK: np.ndarray = np.array([1.0 if a.is_hy else 0.0 for a in ASSET_UNIVERSE])
ESG_MASK: np.ndarray = np.array([1.0 if a.esg_eligible else 0.0 for a in ASSET_UNIVERSE])


def base_correlation_matrix() -> np.ndarray:
    """Return a guaranteed SPD 12x12 correlation matrix via a 3-factor macro loading model.

    Factors: [Equity Growth, Duration / Rates, Inflation / Real Assets]
    """
    loadings = np.array(
        [
            [-0.15, 0.90, -0.10],  # GSEC
            [0.20, 0.80, -0.05],   # AAA_BOND
            [0.35, 0.70, 0.00],    # AA_BOND
            [0.65, 0.30, 0.05],    # HY_CREDIT
            [0.92, -0.05, 0.05],   # LARGE_CAP
            [0.88, -0.08, 0.10],   # MID_CAP
            [0.82, -0.05, 0.12],   # INTL_EQ
            [-0.05, 0.25, 0.85],   # GOLD
            [0.62, 0.25, 0.35],    # REIT_INVIT
            [-0.02, 0.15, 0.05],   # TBILL_CASH
            [0.90, -0.04, 0.04],   # ESG_EQ
            [-0.05, 0.85, -0.05],  # GREEN_BOND
        ],
        dtype=np.float64,
    )
    idio = np.array(
        [0.18, 0.22, 0.25, 0.35, 0.14, 0.20, 0.28, 0.30, 0.42, 0.95, 0.16, 0.22],
        dtype=np.float64,
    )
    raw_cov = loadings @ loadings.T + np.diag(idio)
    inv_std = 1.0 / np.sqrt(np.diag(raw_cov))
    corr = raw_cov * np.outer(inv_std, inv_std)
    np.fill_diagonal(corr, 1.0)
    return corr
