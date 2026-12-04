"""Optional cached yfinance loader with deterministic synthetic fallback on 429/offline."""

from __future__ import annotations

import importlib.util
import logging
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import yfinance as yf

from apms.market.scenarios import sanitize_market_prices
from apms.market.synthetic import generate_synthetic_market
from apms.market.universe import ASSET_UNIVERSE, PROXY_TO_CODE

logger = logging.getLogger(__name__)


def _has_parquet_engine() -> bool:
    return (
        importlib.util.find_spec("pyarrow") is not None
        or importlib.util.find_spec("fastparquet") is not None
    )


def _save_cache(df: pd.DataFrame, cache_stem: Path) -> Path:
    cache_stem.parent.mkdir(parents=True, exist_ok=True)
    if _has_parquet_engine():
        target = cache_stem.with_suffix(".parquet")
        df.to_parquet(target, index=False)
        return target
    target = cache_stem.with_suffix(".csv.gz")
    df.to_csv(target, index=False, compression="gzip")
    return target


def _load_cache(cache_stem: Path) -> pd.DataFrame | None:
    parquet_path = cache_stem.with_suffix(".parquet")
    if parquet_path.exists() and _has_parquet_engine():
        cached = pd.read_parquet(parquet_path)
        cached["trade_date"] = pd.to_datetime(cached["trade_date"]).dt.date
        return cached

    csv_gz_path = cache_stem.with_suffix(".csv.gz")
    if csv_gz_path.exists():
        cached = pd.read_csv(csv_gz_path)
        cached["trade_date"] = pd.to_datetime(cached["trade_date"]).dt.date
        return cached

    return None


def fetch_market_prices_with_fallback(
    start: date = date(2024, 1, 2),
    end: date | None = None,
    *,
    cache_dir: Path = Path("data"),
    seed: int = 42,
    days: int = 504,
) -> pd.DataFrame:
    """Fetch 12-asset proxy prices via yfinance with local cache and synthetic 429 fallback."""
    end_date = end or (start + timedelta(days=int(days * 1.60)))
    cache_stem = cache_dir / f"yfinance_{start.isoformat()}_{end_date.isoformat()}"

    cached = _load_cache(cache_stem)
    if cached is not None and not cached.empty:
        trimmed = cached[cached["trading_day"] <= days].copy()
        return sanitize_market_prices(trimmed)

    tickers = [a.proxy_ticker for a in ASSET_UNIVERSE]
    try:
        raw = yf.download(
            tickers=tickers,
            start=start.isoformat(),
            end=end_date.isoformat(),
            auto_adjust=True,
            multi_level_index=False,
            progress=False,
            threads=False,
        )
        if raw is None or raw.empty:
            raise ValueError("yfinance returned empty dataset")

        # Extract Close prices when multi-column frame is returned
        close_df = raw["Close"].copy() if "Close" in raw else raw.copy()
        close_df = close_df.rename(columns=PROXY_TO_CODE)
        close_df = close_df.reset_index().rename(
            columns={"Date": "trade_date", "index": "trade_date"}
        )
        close_df["trade_date"] = pd.to_datetime(close_df["trade_date"]).dt.date
        close_df = close_df.sort_values("trade_date").head(days).reset_index(drop=True)
        close_df["trading_day"] = range(1, len(close_df) + 1)

        available_codes = [c for c in PROXY_TO_CODE.values() if c in close_df.columns]
        if not available_codes:
            raise ValueError("yfinance response contained none of the configured proxy tickers")

        long_df = close_df.melt(
            id_vars=["trading_day", "trade_date"],
            value_vars=available_codes,
            var_name="asset_code",
            value_name="close_price",
        )
        long_df["source"] = "yfinance"
        long_df["regime_label"] = "LIVE"
        clean_df = sanitize_market_prices(long_df)
        _save_cache(clean_df, cache_stem)
        return clean_df
    except yf.exceptions.YFRateLimitError as exc:
        logger.warning("yfinance rate limited (HTTP 429): %s; falling back to synthetic.", exc)
    except Exception as exc:
        logger.warning("yfinance fetch failed (%s); falling back to synthetic market.", exc)

    return generate_synthetic_market(seed=seed, days=days, start_date=start)
