"""Simulation execution and Server-Sent Events (SSE) streaming endpoint."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from apms.api.deps import AppSettings
from apms.api.schemas import SimulationRunRequest, SimulationRunResponse
from apms.simulation import run_simulation

router = APIRouter(prefix="/api/v1/simulations", tags=["simulations"])


def _sse_frame(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


@router.post("/run", response_model=SimulationRunResponse)
async def trigger_simulation(
    body: SimulationRunRequest,
    request: Request,
    settings: AppSettings,
) -> Any:
    """Run an APMS multi-agent simulation synchronously or via SSE progress streaming."""
    wants_sse = body.stream or "text/event-stream" in request.headers.get("accept", "").lower()
    if not wants_sse:
        summary = await run_simulation(
            accounts=body.accounts,
            days=body.days,
            seed=body.seed,
            mode=body.mode,
            market_source=body.market_source,
            csv_path=body.csv_path,
            inject_shocks=body.inject_shocks,
            auto_resolve_hitl=body.auto_resolve_hitl,
            settings=settings,
        )
        return SimulationRunResponse(**summary.to_dict())

    queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

    async def on_progress(evt: dict[str, Any]) -> None:
        await queue.put(("cycle", evt))

    async def runner_task() -> None:
        try:
            summary = await run_simulation(
                accounts=body.accounts,
                days=body.days,
                seed=body.seed,
                mode=body.mode,
                market_source=body.market_source,
                csv_path=body.csv_path,
                inject_shocks=body.inject_shocks,
                auto_resolve_hitl=body.auto_resolve_hitl,
                settings=settings,
                progress_callback=on_progress,
            )
            await queue.put(("complete", summary.to_dict()))
        except Exception as exc:
            await queue.put(("error", {"detail": str(exc)}))
        finally:
            await queue.put(None)

    task = asyncio.create_task(runner_task())

    async def event_stream() -> AsyncIterator[str]:
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                event_name, payload = item
                yield _sse_frame(event_name, payload)
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
