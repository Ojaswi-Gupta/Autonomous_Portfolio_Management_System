"""Health and readiness endpoints for Render Free and Kubernetes probes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import text

from apms import __version__
from apms.api.deps import AppSettings, DbSession
from apms.api.schemas import HealthResponse, ReadyResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health_check(settings: AppSettings) -> HealthResponse:
    """Fast liveness probe verified by Render Free."""
    return HealthResponse(
        status="ok",
        strict_msgpack=settings.langgraph_strict_msgpack,
        llm_mode=settings.llm_mode,
        version=__version__,
    )


@router.get("/ready", response_model=ReadyResponse)
async def readiness_check(
    request: Request,
    session: DbSession,
    settings: AppSettings,
) -> ReadyResponse:
    """Verify PostgreSQL 18 connectivity, core schema tables, and compiled LangGraph."""
    graph_ready = getattr(request.app.state, "graph", None) is not None
    try:
        await session.execute(text("SELECT 1"))
        cnt_res = await session.execute(text("SELECT COUNT(*) FROM portfolios"))
        portfolios_count = int(cnt_res.scalar_one())
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Database readiness check failed: {exc}",
        ) from exc

    if not graph_ready:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="LangGraph workflow is not initialized.",
        )

    return ReadyResponse(
        status="ready",
        database="ok",
        graph_compiled=True,
        strict_msgpack=settings.langgraph_strict_msgpack,
        portfolios_count=portfolios_count,
    )
