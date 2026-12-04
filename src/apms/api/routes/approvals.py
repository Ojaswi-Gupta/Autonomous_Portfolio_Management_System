"""HITL approval discovery, LangGraph Command(resume=...) execution, and demo interrupt."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, HTTPException, status
from langgraph.types import Command
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from apms.agents import (
    build_run_config,
    make_thread_id,
    mandate_to_dict,
)
from apms.api.deps import CompiledGraph, DbSession
from apms.api.schemas import (
    ApprovalResumeRequest,
    ApprovalResumeResponse,
    PendingApprovalItem,
    PendingApprovalsResponse,
)
from apms.audit import append_audit_event
from apms.compliance.profiles import load_client_mandates
from apms.compliance.rules import (
    ComplianceStatus,
    ComplianceVerdict,
    persist_compliance_decision,
)
from apms.db.ledger import PostingSpec, post_balanced_transaction, quantize_decimal
from apms.db.models import (
    Holding,
    LedgerAccount,
    MarketPrice,
    Order,
    Portfolio,
    RebalanceCycle,
)
from apms.market.analytics import estimate_market_inputs
from apms.market.universe import ASSET_CODES

router = APIRouter(prefix="/api/v1/approvals", tags=["approvals"])

THREAD_ID_RE = re.compile(r"^sim:[A-Za-z0-9_-]+:acct:ACCT_\d{4,6}:cycle:\d+$")
ZERO = Decimal("0.00000000")


def _validate_thread_id(thread_id: str) -> None:
    if not THREAD_ID_RE.match(thread_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid server-constructed thread_id format.",
        )


async def list_pending_approvals_from_db(
    session: AsyncSession,
    graph: Any,
) -> list[PendingApprovalItem]:
    """Inspect PG18 LangGraph checkpoints to find threads paused at hitl_approval."""
    try:
        res = await session.execute(
            text(
                """
                SELECT thread_id
                FROM checkpoint_writes
                WHERE channel = '__interrupt__'
                  AND thread_id LIKE 'sim:%'
                GROUP BY thread_id
                ORDER BY MAX(checkpoint_id) DESC
                LIMIT 100
                """
            )
        )
        thread_ids = [str(r[0]) for r in res.all()]
    except Exception:
        return []

    items: list[PendingApprovalItem] = []
    for tid in thread_ids:
        if not THREAD_ID_RE.match(tid):
            continue
        snap = await graph.aget_state({"configurable": {"thread_id": tid}})
        if snap is None or snap.next != ("hitl_approval",):
            continue
        payload: dict[str, Any] = {}
        for task in getattr(snap, "tasks", ()) or ():
            interrupts = getattr(task, "interrupts", ()) or ()
            if interrupts and isinstance(interrupts[0].value, dict):
                payload = interrupts[0].value
                break
        if not payload:
            continue
        items.append(
            PendingApprovalItem(
                thread_id=tid,
                external_code=str(payload.get("external_code", "")),
                portfolio_id=int(payload.get("portfolio_id", 0)),
                run_id=str(payload.get("run_id", "")),
                cycle_idx=int(payload.get("cycle_idx", 0)),
                rule_ids=[str(r) for r in payload.get("rule_ids", [])],
                reason=str(payload.get("reason", "Drawdown HITL approval required.")),
                order_count=int(payload.get("order_count", 0)),
                target_weights={
                    str(k): float(v) for k, v in dict(payload.get("target_weights", {})).items()
                },
            )
        )
    return items


@router.get("/pending", response_model=PendingApprovalsResponse)
async def get_pending_approvals(
    session: DbSession,
    graph: CompiledGraph,
) -> PendingApprovalsResponse:
    """List all LangGraph workflows currently paused on HITL approval."""
    items = await list_pending_approvals_from_db(session, graph)
    return PendingApprovalsResponse(pending_count=len(items), approvals=items)


async def resume_hitl_thread(
    *,
    thread_id: str,
    body: ApprovalResumeRequest,
    session: AsyncSession,
    graph: Any,
) -> ApprovalResumeResponse:
    """Resume a paused HITL workflow and atomically settle approved orders into PG18."""
    _validate_thread_id(thread_id)
    cfg = build_run_config(thread_id=thread_id)
    snap = await graph.aget_state(cfg)
    if snap is None or not snap.values:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No checkpoint found for thread_id={thread_id!r}.",
        )
    if snap.next != ("hitl_approval",):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Thread {thread_id!r} is not waiting at hitl_approval (next={snap.next}).",
        )

    out = await graph.ainvoke(
        Command(
            resume={
                "approved": body.approved,
                "reviewer": body.reviewer,
                "notes": body.notes,
            }
        ),
        config=cfg,
        durability="exit",
    )

    exec_status = str(out.get("execution_status", "UNKNOWN"))
    order_keys = [str(k) for k in out.get("executed_order_keys", [])]
    portfolio_id = int(out["portfolio_id"])
    external_code = str(out["external_code"])
    run_id = str(out["run_id"])
    cycle_idx = int(out["cycle_idx"])

    cyc = await session.scalar(
        select(RebalanceCycle).where(
            RebalanceCycle.run_id == run_id, RebalanceCycle.cycle_idx == cycle_idx
        )
    )
    if cyc is None:
        cyc = RebalanceCycle(
            run_id=run_id,
            cycle_idx=cycle_idx,
            trading_day=int(out.get("trading_day", 1)),
            trigger_type="HITL_RESUME",
            macro_regime=str(out.get("macro_regime", {}).get("regime", "RISK_OFF")),
            status="COMPLETED",
            completed_at=datetime.now(UTC),
        )
        session.add(cyc)
        await session.flush()

    if body.approved and exec_status == "EXECUTED":
        orders = out.get("proposed_orders", [])
        accts = (
            await session.scalars(
                select(LedgerAccount).where(
                    (LedgerAccount.portfolio_id == portfolio_id)
                    | (LedgerAccount.account_code == "SYSTEM:REALIZED_PNL")
                )
            )
        ).all()
        acct_by_code = {a.account_code: a for a in accts}
        cash_acct = acct_by_code[f"CASH:{external_code}"]
        fee_acct = acct_by_code[f"FEE:{external_code}"]
        pnl_acct = acct_by_code["SYSTEM:REALIZED_PNL"]

        for ord_dict in orders:
            code = str(ord_dict["asset_code"])
            side = str(ord_dict["side"])
            qty = quantize_decimal(ord_dict["quantity"])
            limit_px = quantize_decimal(ord_dict["limit_price"])
            filled_px = quantize_decimal(ord_dict["filled_price"])
            notional = quantize_decimal(ord_dict["notional"])
            slip_fee = quantize_decimal(ord_dict["slippage_fee"])
            brok_fee = quantize_decimal(ord_dict["brokerage_fee"])
            tot_fee = quantize_decimal(ord_dict["total_fee"])
            idem_key = str(ord_dict["idempotency_key"])
            asset_acct = acct_by_code[f"ASSET:{external_code}:{code}"]

            if side == "BUY":
                postings = [
                    PostingSpec(asset_acct.id, "DEBIT", notional),
                    PostingSpec(fee_acct.id, "DEBIT", tot_fee),
                    PostingSpec(cash_acct.id, "CREDIT", quantize_decimal(notional + tot_fee)),
                ]
            else:
                cur_basis = quantize_decimal(asset_acct.balance)
                basis_credit = min(notional, cur_basis)
                gain_credit = quantize_decimal(notional - basis_credit)
                postings = [
                    PostingSpec(cash_acct.id, "DEBIT", quantize_decimal(notional - tot_fee)),
                    PostingSpec(fee_acct.id, "DEBIT", tot_fee),
                ]
                if basis_credit > ZERO:
                    postings.append(PostingSpec(asset_acct.id, "CREDIT", basis_credit))
                if gain_credit > ZERO:
                    postings.append(PostingSpec(pnl_acct.id, "CREDIT", gain_credit))

            await post_balanced_transaction(
                session,
                source="hitl_resume",
                idempotency_key=idem_key,
                description=f"HITL {side} {qty} {code} ({external_code})",
                postings=postings,
            )

            await session.execute(
                pg_insert(Order)
                .values(
                    cycle_id=cyc.id,
                    portfolio_id=portfolio_id,
                    asset_code=code,
                    side=side,
                    quantity=qty,
                    limit_price=limit_px,
                    filled_price=filled_px,
                    notional=notional,
                    slippage_fee=slip_fee,
                    brokerage_fee=brok_fee,
                    idempotency_key=idem_key,
                    status="FILLED",
                )
                .on_conflict_do_nothing(constraint="uq_orders_idempotency_key")
            )

            holding = await session.scalar(
                select(Holding).where(
                    Holding.portfolio_id == portfolio_id,
                    Holding.asset_code == code,
                )
            )
            if holding is not None:
                delta_qty = qty if side == "BUY" else -qty
                holding.quantity = quantize_decimal(max(ZERO, holding.quantity + delta_qty))
                holding.market_price = limit_px
                holding.market_value = quantize_decimal(holding.quantity * limit_px)

        await persist_compliance_decision(
            session,
            portfolio_id=portfolio_id,
            cycle_id=cyc.id,
            verdict=ComplianceVerdict(
                status=ComplianceStatus.PASS,
                rule_ids=["CB_DRAWDOWN_HITL_APPROVED"],
                measured={},
                limits={},
                policy_version="2026.1-HITL",
                reason=f"Approved by {body.reviewer}: {body.notes or 'HITL override approved'}",
            ),
        )
    else:
        await persist_compliance_decision(
            session,
            portfolio_id=portfolio_id,
            cycle_id=cyc.id,
            verdict=ComplianceVerdict(
                status=ComplianceStatus.REJECT,
                rule_ids=["CB_DRAWDOWN_HITL_REJECTED"],
                measured={},
                limits={},
                policy_version="2026.1-HITL",
                reason=f"Rejected by {body.reviewer}: {body.notes or 'Held in safe_fallback'}",
            ),
        )

    await append_audit_event(
        session,
        account_chain_key=external_code,
        event_type="HITL_DECISION_RESUMED",
        actor=body.reviewer,
        payload={
            "thread_id": thread_id,
            "approved": body.approved,
            "reviewer": body.reviewer,
            "notes": body.notes,
            "execution_status": exec_status,
            "orders_executed": len(order_keys),
        },
    )
    await session.commit()

    return ApprovalResumeResponse(
        thread_id=thread_id,
        approved=body.approved,
        reviewer=body.reviewer,
        execution_status=exec_status,
        executed_order_keys=order_keys,
    )


@router.post("/{thread_id}/resume", response_model=ApprovalResumeResponse)
async def resume_pending_approval(
    thread_id: str,
    body: ApprovalResumeRequest,
    session: DbSession,
    graph: CompiledGraph,
) -> ApprovalResumeResponse:
    """Resume a paused HITL workflow from the REST API or Operator Dashboard."""
    return await resume_hitl_thread(
        thread_id=thread_id,
        body=body,
        session=session,
        graph=graph,
    )


@router.post("/demo-interrupt", response_model=PendingApprovalItem)
async def trigger_demo_hitl_interrupt(
    session: DbSession,
    graph: CompiledGraph,
    external_code: str = "ACCT_0001",
) -> PendingApprovalItem:
    """Create a real PG18-checkpointed HITL drawdown interrupt for operator demonstration."""
    mandates = {m.external_code: m for m in await load_client_mandates(session)}
    mandate = mandates.get(external_code)
    if mandate is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Client account {external_code!r} not found.",
        )

    portfolio = await session.get(Portfolio, mandate.portfolio_id)
    cash_acct = (
        await session.get(LedgerAccount, portfolio.cash_ledger_account_id)
        if portfolio and portfolio.cash_ledger_account_id
        else None
    )
    holdings = (
        await session.scalars(
            select(Holding).where(Holding.portfolio_id == mandate.portfolio_id)
        )
    ).all()
    holdings_map = {h.asset_code: h for h in holdings}

    latest_day_res = await session.execute(
        select(MarketPrice.trading_day).order_by(MarketPrice.trading_day.desc()).limit(1)
    )
    latest_day = latest_day_res.scalar_one_or_none() or 1
    px_rows = (
        await session.scalars(
            select(MarketPrice).where(MarketPrice.trading_day == latest_day)
        )
    ).all()
    prices_str = {
        r.asset_code: str(r.close_price) for r in px_rows
    }
    if len(prices_str) < len(ASSET_CODES):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Market prices not seeded yet.",
        )

    import numpy as np

    mu, cov = estimate_market_inputs(np.zeros((10, len(ASSET_CODES))), macro_regime="RISK_OFF")
    run_id = f"hitl_demo_{uuid.uuid4().hex[:8]}"
    thread_id = make_thread_id(run_id=run_id, external_code=external_code, cycle_idx=1)

    nav_val = str(portfolio.nav) if portfolio else "1000000.00000000"
    cash_val = str(cash_acct.balance) if cash_acct else nav_val
    cur_weights = {
        c: float(holdings_map[c].current_weight) if c in holdings_map else 0.0
        for c in ASSET_CODES
    }
    if sum(cur_weights.values()) <= 0.01:
        cur_weights = {}

    as_of_dt = min(datetime.now(UTC), mandate.expires_at - timedelta(days=30))
    if as_of_dt < mandate.assessed_at:
        as_of_dt = mandate.assessed_at + timedelta(days=1)

    state = {
        "run_id": run_id,
        "cycle_idx": 1,
        "trading_day": latest_day,
        "as_of_iso": as_of_dt.isoformat(),
        "portfolio_id": mandate.portfolio_id,
        "client_id": mandate.client_id,
        "external_code": external_code,
        "mandate": mandate_to_dict(mandate),
        "market_inputs": {
            "mu": mu.tolist(),
            "cov": cov.tolist(),
            "prices": prices_str,
            "has_stale_prices": False,
            "equity_20d_ret": -0.05,
            "fi_20d_ret": 0.01,
            "realized_vol_20d": 0.28,
            "shock_label": "LIQUIDITY_CRASH",
            "allow_live_llm": False,
        },
        "portfolio_snapshot": {
            "nav": nav_val,
            "current_cash": cash_val,
            "current_quantities": {
                c: str(holdings_map[c].quantity) if c in holdings_map else "0.00000000"
                for c in ASSET_CODES
            },
            "current_weights": cur_weights,
            "current_drawdown": round(mandate.max_drawdown + 0.03, 4),
            "annualized_turnover": 0.5,
            "cumulative_cost_ratio": 0.001,
        },
    }

    out = await graph.ainvoke(state, config=build_run_config(thread_id=thread_id))
    interrupts = out.get("__interrupt__", [])
    if not interrupts or not isinstance(interrupts[0].value, dict):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                f"Expected HITL interrupt for {external_code}, "
                f"got status={out.get('execution_status')}"
            ),
        )
    payload = interrupts[0].value
    return PendingApprovalItem(
        thread_id=thread_id,
        external_code=external_code,
        portfolio_id=mandate.portfolio_id,
        run_id=run_id,
        cycle_idx=1,
        rule_ids=[str(r) for r in payload.get("rule_ids", ["CB_DRAWDOWN_ESCALATION"])],
        reason=str(payload.get("reason", "Simulated drawdown breach pending HITL approval.")),
        order_count=int(payload.get("order_count", 0)),
        target_weights={
            str(k): float(v) for k, v in dict(payload.get("target_weights", {})).items()
        },
    )
