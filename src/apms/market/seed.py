"""Idempotent PostgreSQL 18 seeder for the 12-asset, 504-day market_prices panel."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

import pandas as pd
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from apms.db.ledger import quantize_decimal
from apms.db.models import MarketPrice
from apms.db.session import create_engine, create_session_factory
from apms.market.fetcher import fetch_market_prices_with_fallback
from apms.market.scenarios import sanitize_market_prices
from apms.market.synthetic import generate_synthetic_market, load_prices_from_csv


async def seed_market_prices(session: AsyncSession, prices_df: pd.DataFrame) -> int:
    """Upsert sanitized market price rows into PostgreSQL market_prices table."""
    clean_df = sanitize_market_prices(prices_df)
    records = [
        {
            "trading_day": int(row.trading_day),
            "trade_date": row.trade_date,
            "asset_code": str(row.asset_code),
            "close_price": quantize_decimal(float(row.close_price)),
            "daily_return": quantize_decimal(float(row.daily_return)),
            "regime_label": str(row.regime_label),
            "is_stale": bool(row.is_stale),
            "source": str(row.source),
        }
        for row in clean_df.itertuples(index=False)
    ]

    chunk_size = 1000
    for start in range(0, len(records), chunk_size):
        chunk = records[start : start + chunk_size]
        stmt = pg_insert(MarketPrice).values(chunk)
        stmt = stmt.on_conflict_do_update(
            constraint="uq_market_prices_day_asset",
            set_={
                "trade_date": stmt.excluded.trade_date,
                "close_price": stmt.excluded.close_price,
                "daily_return": stmt.excluded.daily_return,
                "regime_label": stmt.excluded.regime_label,
                "is_stale": stmt.excluded.is_stale,
                "source": stmt.excluded.source,
            },
        )
        await session.execute(stmt)

    await session.flush()
    return len(records)


async def _run_seed(
    *,
    mode: str,
    seed: int,
    days: int,
    csv_path: str | None,
    inject_shocks: bool,
) -> int:
    if mode == "synthetic":
        df = generate_synthetic_market(seed=seed, days=days, inject_shocks=inject_shocks)
    elif mode == "csv":
        if not csv_path:
            raise ValueError("--csv-path is required when --mode=csv")
        df = load_prices_from_csv(csv_path, max_days=days)
    elif mode == "yfinance":
        df = fetch_market_prices_with_fallback(seed=seed, days=days)
    else:
        raise ValueError(f"Unsupported mode: {mode!r}")

    engine = create_engine()
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session:
            count = await seed_market_prices(session, df)
            await session.commit()
    finally:
        await engine.dispose()

    print(f"[OK] Seeded {count} market_prices rows (mode={mode}, seed={seed}, days={days})")
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed APMS market_prices in PostgreSQL 18.")
    parser.add_argument(
        "--mode",
        choices=["synthetic", "csv", "yfinance"],
        default="synthetic",
        help="Market data source mode.",
    )
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed.")
    parser.add_argument("--days", type=int, default=504, help="Trading days to seed.")
    parser.add_argument("--csv-path", type=Path, help="Optional CSV input when --mode=csv.")
    parser.add_argument(
        "--inject-default-shocks",
        action="store_true",
        help="Inject all 6 stress scenarios across the horizon.",
    )
    args = parser.parse_args()
    asyncio.run(
        _run_seed(
            mode=args.mode,
            seed=args.seed,
            days=args.days,
            csv_path=str(args.csv_path) if args.csv_path else None,
            inject_shocks=args.inject_default_shocks,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
