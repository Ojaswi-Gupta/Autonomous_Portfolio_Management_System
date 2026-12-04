"""Shared pytest fixtures backed by an ephemeral postgres:18-alpine Testcontainer."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from testcontainers.community.postgres import PostgresContainer

from apms.config import Settings, get_settings
from apms.db.session import (
    create_checkpointer_pool,
    create_engine,
    create_session_factory,
    init_checkpointer,
)

ROOT_DIR = Path(__file__).resolve().parent.parent


async def _setup_langgraph_tables(settings: Settings) -> None:
    pool = create_checkpointer_pool(settings, min_size=1, max_size=2)
    await pool.open()
    try:
        await init_checkpointer(pool, settings)
    finally:
        await pool.close()


def _run_migrations_and_setup(db_url: str) -> None:
    os.environ["DATABASE_URL"] = db_url
    os.environ["DIRECT_DATABASE_URL"] = db_url
    os.environ["LANGGRAPH_STRICT_MSGPACK"] = "true"
    get_settings.cache_clear()

    alembic_cfg = Config(str(ROOT_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(ROOT_DIR / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(alembic_cfg, "head")

    settings = Settings(database_url=db_url, direct_database_url=db_url)
    asyncio.run(_setup_langgraph_tables(settings))


@pytest.fixture(scope="session")
def pg18_database_url() -> Iterator[str]:
    """Provide a migrated PostgreSQL 18 database URL via CI override or Testcontainers."""
    override = os.environ.get("APMS_TEST_DATABASE_URL")
    if override:
        _run_migrations_and_setup(override)
        yield override
        return

    with PostgresContainer("postgres:18-alpine", driver="psycopg") as pg:
        url = pg.get_connection_url()
        _run_migrations_and_setup(url)
        yield url


@pytest.fixture
def test_settings(pg18_database_url: str) -> Settings:
    """Return Settings bound to the isolated PG18 test database."""
    return Settings(
        database_url=pg18_database_url,
        direct_database_url=pg18_database_url,
        langgraph_strict_msgpack=True,
        llm_mode="deterministic",
    )


@pytest.fixture
async def db_engine(test_settings: Settings) -> AsyncIterator[AsyncEngine]:
    """Provide an async SQLAlchemy engine scoped to the active test event loop."""
    engine = create_engine(test_settings)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def session_factory(
    db_engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    """Provide an async_sessionmaker bound to the isolated PG18 engine."""
    return create_session_factory(db_engine)
