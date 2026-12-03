"""Six stress scenario injectors and adversarial stale/NaN market price guards."""

from __future__ import annotations

from enum import StrEnum

import numpy as np
import pandas as pd

from apms.market.universe import ASSET_BY_CODE, ASSET_CODES


class StressScenario(StrEnum):
    """Supported deterministic multi-asset stress shock scenarios."""

    LIQUIDITY_CRASH = "LIQUIDITY_CRASH"
    RATE_HIKE_DURATION_SELLOFF = "RATE_HIKE_DURATION_SELLOFF"
    CREDIT_SPREAD_BLOWOUT = "CREDIT_SPREAD_BLOWOUT"
    STAGFLATION_SPIKE = "STAGFLATION_SPIKE"
    EQUITY_CONCENTRATION_MELT_UP = "EQUITY_CONCENTRATION_MELT_UP"
    FLASH_CRASH = "FLASH_CRASH"


# Per-asset single-day return shock multipliers keyed by StressScenario
_SCENARIO_SHOCKS: dict[StressScenario, dict[str, float]] = {
    StressScenario.LIQUIDITY_CRASH: {
        "GSEC": 0.025,
        "AAA_BOND": -0.020,
        "AA_BOND": -0.045,
        "HY_CREDIT": -0.120,
        "LARGE_CAP": -0.150,
        "MID_CAP": -0.180,
        "INTL_EQ": -0.160,
        "GOLD": 0.030,
        "REIT_INVIT": -0.140,
        "TBILL_CASH": 0.0002,
        "ESG_EQ": -0.145,
        "GREEN_BOND": 0.010,
    },
    StressScenario.RATE_HIKE_DURATION_SELLOFF: {
        "GSEC": -0.1125,     # ~150 bps * 7.5y
        "AAA_BOND": -0.078,   # ~150 bps * 5.2y
        "AA_BOND": -0.060,
        "HY_CREDIT": -0.055,
        "LARGE_CAP": -0.040,
        "MID_CAP": -0.055,
        "INTL_EQ": -0.045,
        "GOLD": -0.025,
        "REIT_INVIT": -0.075,
        "TBILL_CASH": 0.0003,
        "ESG_EQ": -0.040,
        "GREEN_BOND": -0.087,
    },
    StressScenario.CREDIT_SPREAD_BLOWOUT: {
        "GSEC": 0.020,
        "AAA_BOND": -0.030,
        "AA_BOND": -0.065,
        "HY_CREDIT": -0.145,
        "LARGE_CAP": -0.055,
        "MID_CAP": -0.075,
        "INTL_EQ": -0.060,
        "GOLD": 0.015,
        "REIT_INVIT": -0.070,
        "TBILL_CASH": 0.0002,
        "ESG_EQ": -0.050,
        "GREEN_BOND": -0.020,
    },
    StressScenario.STAGFLATION_SPIKE: {
        "GSEC": -0.065,
        "AAA_BOND": -0.070,
        "AA_BOND": -0.075,
        "HY_CREDIT": -0.095,
        "LARGE_CAP": -0.090,
        "MID_CAP": -0.105,
        "INTL_EQ": -0.095,
        "GOLD": 0.085,
        "REIT_INVIT": -0.050,
        "TBILL_CASH": 0.0003,
        "ESG_EQ": -0.085,
        "GREEN_BOND": -0.060,
    },
    StressScenario.EQUITY_CONCENTRATION_MELT_UP: {
        "GSEC": -0.010,
        "AAA_BOND": 0.002,
        "AA_BOND": 0.005,
        "HY_CREDIT": 0.025,
        "LARGE_CAP": 0.220,
        "MID_CAP": 0.190,
        "INTL_EQ": 0.140,
        "GOLD": -0.015,
        "REIT_INVIT": 0.090,
        "TBILL_CASH": 0.0001,
        "ESG_EQ": 0.210,
        "GREEN_BOND": -0.005,
    },
    StressScenario.FLASH_CRASH: {
        "GSEC": 0.015,
        "AAA_BOND": -0.010,
        "AA_BOND": -0.025,
        "HY_CREDIT": -0.080,
        "LARGE_CAP": -0.150,
        "MID_CAP": -0.170,
        "INTL_EQ": -0.140,
        "GOLD": 0.020,
        "REIT_INVIT": -0.120,
        "TBILL_CASH": 0.0001,
        "ESG_EQ": -0.145,
        "GREEN_BOND": 0.008,
    },
}

_FLASH_REBOUND: dict[str, float] = {
    "LARGE_CAP": 0.065,
    "MID_CAP": 0.070,
    "INTL_EQ": 0.055,
    "ESG_EQ": 0.060,
    "REIT_INVIT": 0.045,
    "HY_CREDIT": 0.030,
}


class InvalidMarketDataError(ValueError):
    """Raised when market price data cannot be repaired into a valid positive panel."""


def inject_stress_scenario(
    prices_df: pd.DataFrame,
    scenario: StressScenario,
    trigger_day: int,
) -> pd.DataFrame:
    """Inject a cumulative stress shock at ``trigger_day`` and propagate subsequent path levels.

    Accepts long-form DataFrame with columns:
    ``trading_day, trade_date, asset_code, close_price, daily_return, regime_label, is_stale``.
    """
    required_cols = {"trading_day", "asset_code", "close_price", "daily_return"}
    if not required_cols.issubset(prices_df.columns):
        raise InvalidMarketDataError(f"Missing required columns: {required_cols}")

    df = prices_df.copy()
    shocks = _SCENARIO_SHOCKS[scenario]
    max_day = int(df["trading_day"].max())
    if trigger_day < 1 or trigger_day > max_day:
        raise ValueError(f"trigger_day={trigger_day} out of range [1, {max_day}]")

    for code, shock in shocks.items():
        mask_ge = (df["asset_code"] == code) & (df["trading_day"] >= trigger_day)
        df.loc[mask_ge, "close_price"] = df.loc[mask_ge, "close_price"] * (1.0 + shock)

        mask_eq = (df["asset_code"] == code) & (df["trading_day"] == trigger_day)
        df.loc[mask_eq, "daily_return"] = (1.0 + df.loc[mask_eq, "daily_return"]) * (
            1.0 + shock
        ) - 1.0
        df.loc[mask_eq, "regime_label"] = scenario.value

    if scenario == StressScenario.FLASH_CRASH and trigger_day + 1 <= max_day:
        for code, rebound in _FLASH_REBOUND.items():
            mask_ge = (df["asset_code"] == code) & (df["trading_day"] >= trigger_day + 1)
            df.loc[mask_ge, "close_price"] = df.loc[mask_ge, "close_price"] * (1.0 + rebound)
            mask_eq = (df["asset_code"] == code) & (df["trading_day"] == trigger_day + 1)
            df.loc[mask_eq, "daily_return"] = (1.0 + df.loc[mask_eq, "daily_return"]) * (
                1.0 + rebound
            ) - 1.0
            df.loc[mask_eq, "regime_label"] = "FLASH_REBOUND"

    return df


def inject_default_stress_schedule(prices_df: pd.DataFrame) -> pd.DataFrame:
    """Inject all 6 stress scenarios at spaced trading days across a 504-day horizon."""
    max_day = int(prices_df["trading_day"].max())
    schedule = [
        (StressScenario.RATE_HIKE_DURATION_SELLOFF, min(65, max_day)),
        (StressScenario.CREDIT_SPREAD_BLOWOUT, min(145, max_day)),
        (StressScenario.EQUITY_CONCENTRATION_MELT_UP, min(230, max_day)),
        (StressScenario.LIQUIDITY_CRASH, min(315, max_day)),
        (StressScenario.STAGFLATION_SPIKE, min(400, max_day)),
        (StressScenario.FLASH_CRASH, min(465, max_day)),
    ]
    df = prices_df.copy()
    for scenario, day in schedule:
        if day >= 2:
            df = inject_stress_scenario(df, scenario, day)
    return df


def sanitize_market_prices(prices_df: pd.DataFrame) -> pd.DataFrame:
    """Repair missing dates/assets, NaN/inf/non-positive prices, and tag repaired rows stale."""
    if prices_df.empty:
        raise InvalidMarketDataError("Market price input is empty.")

    df = prices_df.copy()
    df = df[df["asset_code"].isin(ASSET_CODES)].copy()
    if df.empty:
        raise InvalidMarketDataError("No recognized APMS asset codes found in input.")

    df["trading_day"] = df["trading_day"].astype(int)
    df["close_price"] = pd.to_numeric(df["close_price"], errors="coerce")
    if "is_stale" not in df.columns:
        df["is_stale"] = False
    if "regime_label" not in df.columns:
        df["regime_label"] = "NORMAL"
    if "source" not in df.columns:
        df["source"] = "external"

    # Identify invalid (NaN, inf, <= 0) price observations before repair
    bad_mask = (~np.isfinite(df["close_price"])) | (df["close_price"] <= 0.0)
    df.loc[bad_mask, "close_price"] = np.nan
    df.loc[bad_mask, "is_stale"] = True

    all_days = sorted(df["trading_day"].unique().tolist())
    day_to_date = (
        df.dropna(subset=["trade_date"])
        .drop_duplicates(subset=["trading_day"])
        .set_index("trading_day")["trade_date"]
        .to_dict()
    )

    grid = pd.MultiIndex.from_product(
        [all_days, list(ASSET_CODES)], names=["trading_day", "asset_code"]
    ).to_frame(index=False)
    merged = grid.merge(df, on=["trading_day", "asset_code"], how="left")
    merged["trade_date"] = merged["trading_day"].map(day_to_date)

    # Rows newly synthesized due to missing asset slots are stale
    missing_row = merged["close_price"].isna()
    merged["is_stale"] = merged["is_stale"].fillna(True).astype(bool) | missing_row
    merged["regime_label"] = merged["regime_label"].fillna("NORMAL").astype(str)
    merged["source"] = merged["source"].fillna("repaired").astype(str)

    # Forward-fill per asset, then fall back to first valid observation or universe init_price
    merged = merged.sort_values(["asset_code", "trading_day"]).reset_index(drop=True)
    merged["close_price"] = merged.groupby("asset_code")["close_price"].ffill()
    merged["close_price"] = merged.groupby("asset_code")["close_price"].bfill()

    still_nan = merged["close_price"].isna()
    if still_nan.any():
        merged.loc[still_nan, "close_price"] = merged.loc[still_nan, "asset_code"].map(
            lambda c: ASSET_BY_CODE[c].init_price
        )
        merged.loc[still_nan, "is_stale"] = True

    merged["daily_return"] = (
        merged.groupby("asset_code")["close_price"].pct_change().fillna(0.0)
    )
    merged = merged.sort_values(["trading_day", "asset_code"]).reset_index(drop=True)

    # Final strict invariant check
    if not np.all(np.isfinite(merged["close_price"])) or (merged["close_price"] <= 0.0).any():
        raise InvalidMarketDataError("Sanitization failed to ensure strictly positive prices.")

    return merged[
        [
            "trading_day",
            "trade_date",
            "asset_code",
            "close_price",
            "daily_return",
            "regime_label",
            "is_stale",
            "source",
        ]
    ]
