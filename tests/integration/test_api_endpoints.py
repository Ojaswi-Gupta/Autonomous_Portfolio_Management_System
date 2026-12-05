"""Integration tests for FastAPI 0.165 REST/SSE endpoints and Jinja2/HTMX dashboard."""

from __future__ import annotations

import json
import re
from pathlib import Path

import httpx
import pytest

from apms.api import create_app
from apms.config import Settings
from apms.market.synthetic import generate_synthetic_market
from apms.simulation import run_simulation


async def test_end_to_end_api_sse_hitl_and_dashboard_routes(
    test_settings: Settings,
) -> None:
    """Exercise mini simulation + full FastAPI lifespan + REST/SSE + HTMX dashboard."""
    summary = await run_simulation(
        accounts=5,
        days=45,
        seed=42,
        mode="deterministic",
        inject_shocks=False,
        settings=test_settings,
    )
    assert summary.accounts == 5
    assert summary.compliance_breaches == 0
    assert summary.unbalanced_tx == 0
    assert summary.broken_audit_chains == 0

    app = create_app(test_settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r_health = await client.get("/health")
            assert r_health.status_code == 200 and r_health.json()["strict_msgpack"] is True

            r_fav = await client.get("/favicon.ico")
            assert r_fav.status_code == 204

            r_ready = await client.get("/ready")
            assert r_ready.status_code == 200 and r_ready.json()["portfolios_count"] >= 5

            r_ports = await client.get("/api/v1/portfolios")
            assert r_ports.status_code == 200 and r_ports.json()["total_accounts"] >= 5

            r_hold = await client.get("/api/v1/portfolios/1/holdings")
            assert r_hold.status_code == 200 and len(r_hold.json()["holdings"]) == 12

            r_met = await client.get("/api/v1/portfolios/1/metrics")
            assert r_met.status_code == 200 and r_met.json()["risk_profile"] is not None

            r_audit = await client.get("/api/v1/audit/ACCT_0001/verify")
            assert r_audit.status_code == 200 and r_audit.json()["intact"] is True

            # Missing portfolio returns 404
            r_404 = await client.get("/api/v1/portfolios/999999/holdings")
            assert r_404.status_code == 404

            # Trigger HITL interrupt and approve via API
            r_demo = await client.post("/api/v1/approvals/demo-interrupt?external_code=ACCT_0001")
            assert r_demo.status_code == 200
            tid = r_demo.json()["thread_id"]

            r_pend = await client.get("/api/v1/approvals/pending")
            assert r_pend.status_code == 200
            assert any(a["thread_id"] == tid for a in r_pend.json()["approvals"])

            r_res = await client.post(
                f"/api/v1/approvals/{tid}/resume",
                json={"approved": True, "reviewer": "pytest_api", "notes": "Approve"},
            )
            assert r_res.status_code == 200 and r_res.json()["approved"] is True

            # SSE streaming simulation endpoint
            events: list[str] = []
            async with client.stream(
                "POST",
                "/api/v1/simulations/run",
                json={
                    "accounts": 2,
                    "days": 25,
                    "seed": 42,
                    "mode": "deterministic",
                    "inject_shocks": False,
                    "stream": True,
                },
            ) as stream_resp:
                assert stream_resp.status_code == 200
                async for line in stream_resp.aiter_lines():
                    if line.startswith("event: "):
                        events.append(line.split(": ", 1)[1])
                    elif line.startswith("data: ") and events and events[-1] == "complete":
                        data = json.loads(line[6:])
                        assert data["compliance_breaches"] == 0
                        assert data["unbalanced_tx"] == 0
            assert "cycle" in events and "complete" in events

            # Dashboard SPA root & static assets + legacy HTMX partials
            r_root = await client.get("/")
            assert r_root.status_code == 200
            for asset_path in re.findall(r'(/assets/[^"\']+)', r_root.text):
                r_asset = await client.get(asset_path)
                assert r_asset.status_code == 200

            for path in [
                "/ui/partials/portfolios/1",
                "/ui/partials/compliance?verdict=PASS",
                "/ui/partials/approvals",
                "/ui/partials/audit-verify?account_id=ACCT_0001",
            ]:
                resp = await client.get(path)
                assert resp.status_code == 200

            r_ui_demo = await client.post(
                "/ui/approvals/demo-interrupt",
                content="external_code=ACCT_0002",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert r_ui_demo.status_code == 200 and "ACCT_0002" in r_ui_demo.text


async def test_custom_csv_market_source_and_day_clamping(
    test_settings: Settings,
    tmp_path: Path,
) -> None:
    """Verify real/custom CSV ingestion and graceful clamping when CSV < requested days."""
    synth = generate_synthetic_market(seed=9, days=25, inject_shocks=False)
    wide = synth.pivot(index="trade_date", columns="asset_code", values="close_price")
    csv_file = tmp_path / "out_of_sample_25d.csv"
    wide.to_csv(csv_file)

    with pytest.raises(ValueError, match="csv_path is required"):
        await run_simulation(
            accounts=2,
            days=25,
            market_source="csv",
            settings=test_settings,
        )

    summary = await run_simulation(
        accounts=3,
        days=60,
        seed=9,
        mode="deterministic",
        market_source="csv",
        csv_path=csv_file,
        inject_shocks=False,
        settings=test_settings,
    )
    assert summary.accounts == 3
    assert summary.trading_days == 25
    assert summary.compliance_breaches == 0
    assert summary.unbalanced_tx == 0
    assert summary.broken_audit_chains == 0


async def test_overview_onboarding_and_csv_upload_endpoints(
    test_settings: Settings,
) -> None:
    """Exercise Phase 1 overview, compliance log, client onboarding, and CSV upload APIs."""
    app = create_app(test_settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r_ov = await client.get("/api/v1/overview")
            assert r_ov.status_code == 200
            ov = r_ov.json()
            assert ov["compliance_breaches"] == 0
            assert ov["unbalanced_tx"] == 0
            assert len(ov["benchmark_series"]) > 0

            r_comp = await client.get("/api/v1/compliance/decisions?verdict=PASS&limit=10")
            assert r_comp.status_code == 200
            assert isinstance(r_comp.json()["decisions"], list)

            onboard_payload = {
                "external_code": "REAL_INST_01",
                "name": "Apex Endowment Fund",
                "archetype": "ESG_INSTITUTIONAL",
                "initial_aum": 3500000.0,
                "restricted_tickers": ["GOLD"],
            }
            r_onb = await client.post("/api/v1/portfolios/onboard", json=onboard_payload)
            assert r_onb.status_code == 201
            onb = r_onb.json()
            assert onb["portfolio"]["external_code"] == "REAL_INST_01"
            assert onb["cash_balance"] == 3500000.0

            r_dup = await client.post("/api/v1/portfolios/onboard", json=onboard_payload)
            assert r_dup.status_code == 409

            r_bad_tick = await client.post(
                "/api/v1/portfolios/onboard",
                json={
                    "external_code": "REAL_INST_02",
                    "name": "Bad Ticker Client",
                    "archetype": "MODERATE",
                    "initial_aum": 500000.0,
                    "restricted_tickers": ["INVALID_CODE"],
                },
            )
            assert r_bad_tick.status_code == 422

            r_chain = await client.get("/api/v1/audit/REAL_INST_01/verify")
            assert r_chain.status_code == 200 and r_chain.json()["intact"] is True

            synth = generate_synthetic_market(seed=11, days=22, inject_shocks=False)
            csv_text = synth.pivot(
                index="trade_date", columns="asset_code", values="close_price"
            ).to_csv()
            r_up = await client.post(
                "/api/v1/simulations/upload-csv",
                json={"csv_content": csv_text, "filename": "pytest_upload.csv"},
            )
            assert r_up.status_code == 200
            up_data = r_up.json()
            assert up_data["trading_days"] == 22
            Path(up_data["csv_path"]).unlink(missing_ok=True)

            r_bad_csv = await client.post(
                "/api/v1/simulations/upload-csv",
                json={
                    "csv_content": "trade_date,UNKNOWN_COL\n2024-01-02,10\n",
                    "filename": "b.csv",
                },
            )
            assert r_bad_csv.status_code == 422
