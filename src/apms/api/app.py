"""FastAPI 0.165 application factory with lifespan-compiled LangGraph 1.2 workflow."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Response
from fastapi.staticfiles import StaticFiles

from apms import __version__
from apms.agents import build_portfolio_graph
from apms.api.routes import (
    approvals_router,
    audit_router,
    health_router,
    overview_router,
    portfolios_router,
    simulations_router,
)
from apms.config import Settings, get_settings
from apms.db.session import (
    create_checkpointer_pool,
    create_engine,
    create_session_factory,
    init_checkpointer,
)
from apms.ui import ui_router


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construct the APMS FastAPI application with worker-scoped LangGraph compilation."""
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if not cfg.langgraph_strict_msgpack:
            raise RuntimeError("LANGGRAPH_STRICT_MSGPACK must be true.")
        os.environ["LANGGRAPH_STRICT_MSGPACK"] = "true"

        engine = create_engine(cfg)
        session_factory = create_session_factory(engine)
        pool = create_checkpointer_pool(cfg, min_size=2, max_size=12)
        await pool.open()
        checkpointer = await init_checkpointer(pool, cfg)
        compiled_graph = build_portfolio_graph(checkpointer=checkpointer)

        app.state.settings = cfg
        app.state.engine = engine
        app.state.session_factory = session_factory
        app.state.pool = pool
        app.state.checkpointer = checkpointer
        app.state.graph = compiled_graph

        try:
            yield
        finally:
            await pool.close()
            await engine.dispose()

    application = FastAPI(
        title="Autonomous Portfolio Management System (APMS)",
        version=__version__,
        description=(
            "Multi-agent portfolio management API with analytical-Jacobian SLSQP, "
            "SEBI IA + FINRA Rule 2111 compliance gate, PG18 double-entry ledger, "
            "and SHA-256 hash-chained audit verification."
        ),
        lifespan=lifespan,
    )

    application.include_router(health_router)
    application.include_router(overview_router)
    application.include_router(portfolios_router)
    application.include_router(simulations_router)
    application.include_router(approvals_router)
    application.include_router(audit_router)
    application.include_router(ui_router)

    spa_assets = Path(__file__).resolve().parent.parent / "ui" / "dist" / "assets"
    if spa_assets.is_dir():
        application.mount("/assets", StaticFiles(directory=str(spa_assets)), name="spa-assets")

    @application.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> Response:
        """Return empty 204 so browser favicon requests do not log 404 noise."""
        return Response(status_code=204)

    return application


app = create_app()
