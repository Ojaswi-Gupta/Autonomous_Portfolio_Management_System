"""FastAPI dependency providers backed by lifespan-initialized app.state."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from apms.config import Settings


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield an async SQLAlchemy session from the lifespan-managed sessionmaker."""
    session_factory = request.app.state.session_factory
    async with session_factory() as session:
        yield session


def get_compiled_graph(request: Request) -> Any:
    """Return the worker-scoped LangGraph compiled workflow."""
    return request.app.state.graph


def get_app_settings(request: Request) -> Settings:
    """Return Settings attached during FastAPI lifespan startup."""
    return request.app.state.settings


DbSession = Annotated[AsyncSession, Depends(get_db_session)]
CompiledGraph = Annotated[Any, Depends(get_compiled_graph)]
AppSettings = Annotated[Settings, Depends(get_app_settings)]
