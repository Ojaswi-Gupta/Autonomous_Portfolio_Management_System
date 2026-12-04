"""Integration tests for LangGraph 1.2 PG18 HITL checkpointing and restart recovery."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from langgraph.types import Command

from apms.agents import (
    build_portfolio_graph,
    build_run_config,
    create_run_control,
    make_thread_id,
    mandate_to_dict,
)
from apms.compliance import ARCHETYPE_BASELINES, ClientArchetype, ClientMandate
from apms.config import Settings
from apms.db.session import create_checkpointer_pool, init_checkpointer
from apms.market.analytics import estimate_market_inputs
from apms.market.synthetic import generate_synthetic_market
from apms.market.universe import ASSET_CODES


def _sample_inputs() -> tuple[ClientMandate, dict[str, object]]:
    assessed = datetime(2024, 1, 2, tzinfo=UTC)
    base = ARCHETYPE_BASELINES[ClientArchetype.CONSERVATIVE]
    mandate = ClientMandate(
        client_id=101,
        portfolio_id=101,
        external_code="ACCT_9999",
        archetype=ClientArchetype.CONSERVATIVE,
        consent_signed=True,
        advisory_agreement_signed=True,
        assessed_at=assessed,
        expires_at=assessed + timedelta(days=365),
        restricted_tickers=("GOLD",),
        risk_aversion=base.risk_aversion,
        max_equity=base.max_equity,
        min_cash=base.min_cash,
        max_single=base.max_single,
        allow_hy=base.allow_hy,
        esg_only=base.esg_only,
        max_fi_duration=base.max_fi_duration,
        max_drawdown=base.max_drawdown,
    )

    df = generate_synthetic_market(seed=42, days=40)
    rets = df.pivot(index="trading_day", columns="asset_code", values="daily_return")[
        list(ASSET_CODES)
    ].to_numpy()
    px = df.pivot(index="trading_day", columns="asset_code", values="close_price")[
        list(ASSET_CODES)
    ].iloc[-1]
    mu, cov = estimate_market_inputs(rets[1:], macro_regime="RISK_OFF")

    market_inputs = {
        "mu": mu.tolist(),
        "cov": cov.tolist(),
        "prices": {c: f"{float(px[c]):.8f}" for c in ASSET_CODES},
        "has_stale_prices": False,
        "equity_20d_ret": -0.05,
        "fi_20d_ret": 0.01,
        "realized_vol_20d": 0.25,
        "allow_live_llm": False,
    }
    return mandate, market_inputs


async def test_hitl_interrupt_survives_pool_restart_and_resumes(
    test_settings: Settings,
) -> None:
    """Pause in hitl_approval, close pool/graph completely, reopen, and resume via Command."""
    mandate, market_inputs = _sample_inputs()
    run_id = f"restart_{uuid.uuid4().hex[:8]}"
    thread_id = make_thread_id(run_id=run_id, external_code=mandate.external_code, cycle_idx=1)
    cfg = build_run_config(thread_id=thread_id)

    state = {
        "run_id": run_id,
        "cycle_idx": 1,
        "trading_day": 40,
        "as_of_iso": "2024-03-10T16:00:00+00:00",
        "portfolio_id": mandate.portfolio_id,
        "client_id": mandate.client_id,
        "external_code": mandate.external_code,
        "mandate": mandate_to_dict(mandate),
        "market_inputs": market_inputs,
        "portfolio_snapshot": {
            "nav": "1000000.00000000",
            "current_cash": "1000000.00000000",
            "current_quantities": {},
            "current_weights": {},
            "current_drawdown": mandate.max_drawdown + 0.04,
            "annualized_turnover": 0.0,
            "cumulative_cost_ratio": 0.0,
        },
    }

    # Worker 1 pauses at interrupt() and exits
    pool1 = create_checkpointer_pool(test_settings, min_size=1, max_size=4)
    await pool1.open()
    try:
        cp1 = await init_checkpointer(pool1, test_settings)
        g1 = build_portfolio_graph(checkpointer=cp1)
        paused = await g1.ainvoke(state, config=cfg)
        assert "__interrupt__" in paused
        snap = await g1.aget_state(cfg)
        assert snap.next == ("hitl_approval",)
    finally:
        await pool1.close()

    # Worker 2 starts fresh and resumes from PostgreSQL 18 checkpoint
    pool2 = create_checkpointer_pool(test_settings, min_size=1, max_size=4)
    await pool2.open()
    try:
        cp2 = await init_checkpointer(pool2, test_settings)
        g2 = build_portfolio_graph(checkpointer=cp2)
        resumed = await g2.ainvoke(
            Command(resume={"approved": True, "reviewer": "restart_ops"}),
            config=cfg,
            durability="exit",
        )
        assert resumed["execution_status"] == "EXECUTED"
        assert resumed["hitl_decision"] == {"approved": True, "reviewer": "restart_ops"}
        assert all(
            k.startswith(f"order:{run_id}:{mandate.external_code}:1:")
            for k in resumed["executed_order_keys"]
        )
    finally:
        await pool2.close()


async def test_expired_sebi_rejected_hitl_and_error_handler_fallback(
    test_settings: Settings,
) -> None:
    """Verify SEBI expiry, rejected HITL resume, error_handler, and RunControl."""
    mandate, market_inputs = _sample_inputs()
    pool = create_checkpointer_pool(test_settings, min_size=1, max_size=4)
    await pool.open()
    try:
        cp = await init_checkpointer(pool, test_settings)
        graph = build_portfolio_graph(checkpointer=cp)

        # 1. Expired SEBI risk profile routes cleanly to safe_fallback
        expired_mandate = replace(
            mandate,
            expires_at=datetime(2024, 2, 1, tzinfo=UTC),
        )
        t1 = make_thread_id(
            run_id=f"exp_{uuid.uuid4().hex[:6]}", external_code=mandate.external_code, cycle_idx=1
        )
        out_exp = await graph.ainvoke(
            {
                "run_id": "exp_run",
                "cycle_idx": 1,
                "trading_day": 40,
                "as_of_iso": "2024-06-01T16:00:00+00:00",
                "portfolio_id": 1,
                "client_id": 1,
                "external_code": mandate.external_code,
                "mandate": mandate_to_dict(expired_mandate),
                "market_inputs": market_inputs,
                "portfolio_snapshot": {
                    "nav": "1000000.00000000",
                    "current_cash": "1000000.00000000",
                    "current_quantities": {},
                    "current_weights": {},
                    "current_drawdown": 0.0,
                    "annualized_turnover": 0.0,
                    "cumulative_cost_ratio": 0.0,
                },
            },
            config=build_run_config(thread_id=t1),
        )
        assert out_exp["execution_status"] == "SKIPPED_SAFE_FALLBACK"
        assert "SEBI_PROFILE_EXPIRED" in out_exp["compliance_verdict"]["rule_ids"]

        # 2. Rejected HITL routes to safe_fallback
        t2 = make_thread_id(
            run_id=f"rej_{uuid.uuid4().hex[:6]}", external_code=mandate.external_code, cycle_idx=2
        )
        cfg2 = build_run_config(thread_id=t2)
        await graph.ainvoke(
            {
                "run_id": "rej_run",
                "cycle_idx": 2,
                "trading_day": 40,
                "as_of_iso": "2024-03-10T16:00:00+00:00",
                "portfolio_id": 1,
                "client_id": 1,
                "external_code": mandate.external_code,
                "mandate": mandate_to_dict(mandate),
                "market_inputs": market_inputs,
                "portfolio_snapshot": {
                    "nav": "1000000.00000000",
                    "current_cash": "1000000.00000000",
                    "current_quantities": {},
                    "current_weights": {},
                    "current_drawdown": mandate.max_drawdown + 0.05,
                    "annualized_turnover": 0.0,
                    "cumulative_cost_ratio": 0.0,
                },
            },
            config=cfg2,
        )
        out_rej = await graph.ainvoke(
            Command(resume={"approved": False, "reviewer": "risk_officer"}),
            config=cfg2,
        )
        assert out_rej["execution_status"] == "SKIPPED_SAFE_FALLBACK"

        # 3. Node error_handler routes via Command(goto='safe_fallback')
        t3 = make_thread_id(
            run_id=f"err_{uuid.uuid4().hex[:6]}", external_code=mandate.external_code, cycle_idx=3
        )
        out_err = await graph.ainvoke(
            {
                "run_id": "err_run",
                "cycle_idx": 3,
                "trading_day": 40,
                "as_of_iso": "2024-03-10T16:00:00+00:00",
                "portfolio_id": 1,
                "client_id": 1,
                "external_code": mandate.external_code,
                "mandate": mandate_to_dict(mandate),
                "market_inputs": market_inputs,
                "portfolio_snapshot": {
                    "nav": "1000000.00000000",
                    "current_cash": "1000000.00000000",
                    "current_quantities": {},
                    "current_weights": {},
                    "current_drawdown": 0.0,
                    "annualized_turnover": 0.0,
                    "cumulative_cost_ratio": 0.0,
                },
                "simulate_node_error": True,
            },
            config=build_run_config(thread_id=t3),
        )
        assert out_err["execution_status"] == "SKIPPED_SAFE_FALLBACK"
        assert len(out_err["errors"]) == 1
    finally:
        await pool.close()

    rc = create_run_control()
    rc.request_drain("SIGINT")
    assert rc.drain_requested and rc.drain_reason == "SIGINT"
