"""Async PostgreSQL 18 session, psycopg3 pool, and LangGraph checkpointer bootstrap."""

from __future__ import annotations

import os
from typing import Any

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from apms.config import Settings, get_settings


def create_engine(settings: Settings | None = None) -> AsyncEngine:
    """Create SQLAlchemy 2.1 async engine configured for psycopg3 and Neon PgBouncer."""
    cfg = settings or get_settings()
    return create_async_engine(
        cfg.database_url,
        echo=False,
        pool_pre_ping=True,
        connect_args={"prepare_threshold": None},
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create an async_sessionmaker with expire_on_commit disabled."""
    return async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


def create_checkpointer_pool(
    settings: Settings | None = None,
    *,
    min_size: int = 1,
    max_size: int = 10,
) -> AsyncConnectionPool[Any]:
    """Build a psycopg_pool.AsyncConnectionPool compatible with AsyncPostgresSaver and Neon."""
    cfg = settings or get_settings()
    return AsyncConnectionPool(
        conninfo=cfg.psycopg_pool_dsn,
        min_size=min_size,
        max_size=max_size,
        open=False,
        kwargs={
            "autocommit": True,
            "row_factory": dict_row,
            "prepare_threshold": None,
        },
    )


async def init_checkpointer(
    pool: AsyncConnectionPool[Any],
    settings: Settings | None = None,
) -> AsyncPostgresSaver:
    """Initialize LangGraph AsyncPostgresSaver with strict msgpack deserialization enforced."""
    cfg = settings or get_settings()
    if not cfg.langgraph_strict_msgpack:
        raise ValueError("LANGGRAPH_STRICT_MSGPACK must remain true.")
    os.environ["LANGGRAPH_STRICT_MSGPACK"] = "true"

    checkpointer = AsyncPostgresSaver(pool)
    await checkpointer.setup()
    return checkpointer
