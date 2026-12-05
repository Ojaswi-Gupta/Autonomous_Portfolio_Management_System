"""Simulation execution and Server-Sent Events (SSE) streaming endpoint."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse

from apms.api.deps import AppSettings
from apms.api.schemas import (
    MarketCsvUploadRequest,
    MarketCsvUploadResponse,
    SimulationRunRequest,
    SimulationRunResponse,
)
from apms.market.scenarios import InvalidMarketDataError
from apms.market.synthetic import load_prices_from_csv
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


@router.post("/upload-csv", response_model=MarketCsvUploadResponse)
async def upload_market_csv(body: MarketCsvUploadRequest) -> MarketCsvUploadResponse:
    """Validate and save a custom CSV market dataset for real-data simulations."""
    safe_stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(body.filename).name)
    if not safe_stem.lower().endswith(".csv"):
        safe_stem = f"{safe_stem}.csv"
    upload_dir = Path("data") / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    target_path = upload_dir / safe_stem
    target_path.write_text(body.csv_content, encoding="utf-8")

    try:
        df = load_prices_from_csv(target_path)
    except (InvalidMarketDataError, ValueError, KeyError) as exc:
        target_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid CSV market dataset: {exc}",
        ) from exc

    dates = sorted(d.isoformat() for d in df["trade_date"].dropna().unique())
    assets = sorted(str(a) for a in df["asset_code"].unique())
    return MarketCsvUploadResponse(
        csv_path=str(target_path),
        trading_days=int(df["trading_day"].max()),
        assets_loaded=assets,
        start_date=dates[0] if dates else "",
        end_date=dates[-1] if dates else "",
    )
