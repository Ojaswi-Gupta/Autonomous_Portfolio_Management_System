"""Jinja2 + HTMX server-rendered UI routes for the APMS operator dashboard."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any
from urllib.parse import parse_qs

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from apms.api.deps import CompiledGraph, DbSession
from apms.api.routes.approvals import (
    list_pending_approvals_from_db,
    resume_hitl_thread,
    trigger_demo_hitl_interrupt,
)
from apms.api.schemas import ApprovalResumeRequest
from apms.audit.verifier import verify_account_chain, verify_all_accounts
from apms.db.models import (
    AuditEvent,
    Client,
    ComplianceDecision,
    Holding,
    LedgerAccount,
    Order,
    Portfolio,
    RiskProfile,
)

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter(tags=["ui"])


async def _load_dashboard_context(
    session: AsyncSession,
    graph: Any,
    *,
    archetype: str | None = None,
) -> dict[str, Any]:
    port_stmt = (
        select(Client, Portfolio)
        .join(Portfolio, Portfolio.client_id == Client.id)
        .order_by(Client.external_code.asc())
    )
    if archetype and archetype != "ALL":
        port_stmt = port_stmt.where(Client.archetype == archetype)
    rows = (await session.execute(port_stmt)).all()

    portfolios = [
        {
            "id": p.id,
            "external_code": c.external_code,
            "name": c.name,
            "archetype": c.archetype,
            "nav": float(p.nav),
            "peak_nav": float(p.peak_nav),
            "current_drawdown": float(p.current_drawdown),
            "annualized_turnover": float(p.annualized_turnover),
            "cumulative_cost_ratio": float(p.cumulative_cost_ratio),
            "status": p.status,
        }
        for c, p in rows
    ]

    all_rows = (
        await session.execute(
            select(Client.archetype, Portfolio.nav, Portfolio.current_drawdown)
            .join(Portfolio, Portfolio.client_id == Client.id)
        )
    ).all()

    arch_stats: dict[str, dict[str, Any]] = {}
    fleet_nav = 0.0
    for arch, nav_val, dd_val in all_rows:
        n_f = float(nav_val)
        d_f = float(dd_val)
        fleet_nav += n_f
        bucket = arch_stats.setdefault(
            arch, {"archetype": arch, "accounts": 0, "total_nav": 0.0, "max_dd": 0.0}
        )
        bucket["accounts"] += 1
        bucket["total_nav"] += n_f
        bucket["max_dd"] = max(bucket["max_dd"], d_f)

    archetype_list = [arch_stats[k] for k in sorted(arch_stats.keys())]

    orders_count = int((await session.execute(select(func.count(Order.id)))).scalar_one())
    unbalanced_res = await session.execute(
        text(
            """
            SELECT COUNT(*) FROM (
                SELECT transaction_id FROM ledger_postings
                GROUP BY transaction_id
                HAVING SUM(CASE WHEN side='DEBIT' THEN amount ELSE 0 END)
                    <> SUM(CASE WHEN side='CREDIT' THEN amount ELSE 0 END)
            ) t
            """
        )
    )
    unbalanced_tx = int(unbalanced_res.scalar_one())
    breach_res = await session.execute(
        text(
            """
            SELECT COUNT(*) FROM orders o
            WHERE o.status = 'FILLED'
              AND NOT EXISTS (
                  SELECT 1 FROM compliance_decisions cd
                  WHERE cd.portfolio_id = o.portfolio_id
                    AND cd.cycle_id = o.cycle_id
                    AND cd.verdict = 'PASS'
              )
            """
        )
    )
    compliance_breaches = int(breach_res.scalar_one())

    chains = await verify_all_accounts(session)
    intact_chains = sum(1 for c in chains if c.intact)

    decisions_rows = (
        await session.execute(
            select(ComplianceDecision, Client.external_code)
            .join(Portfolio, Portfolio.id == ComplianceDecision.portfolio_id)
            .join(Client, Client.id == Portfolio.client_id)
            .order_by(ComplianceDecision.id.desc())
            .limit(25)
        )
    ).all()
    recent_decisions = [
        {
            "id": d.id,
            "external_code": ext_code,
            "verdict": d.verdict,
            "rule_ids": ", ".join(d.rule_ids or []),
            "policy_version": d.policy_version,
            "reason": d.reason,
        }
        for d, ext_code in decisions_rows
    ]

    pending_approvals = await list_pending_approvals_from_db(session, graph)
    account_codes = [p["external_code"] for p in portfolios] or ["ACCT_0001"]

    return {
        "fleet_nav": fleet_nav,
        "total_accounts": len(all_rows),
        "orders_count": orders_count,
        "compliance_breaches": compliance_breaches,
        "unbalanced_tx": unbalanced_tx,
        "intact_chains": intact_chains,
        "total_chains": len(chains),
        "archetype_list": archetype_list,
        "portfolios": portfolios,
        "recent_decisions": recent_decisions,
        "pending_approvals": pending_approvals,
        "account_codes": account_codes,
        "selected_archetype": archetype or "ALL",
    }


@router.get("/", response_class=HTMLResponse)
async def operator_dashboard(
    request: Request,
    session: DbSession,
    graph: CompiledGraph,
    archetype: Annotated[str, Query()] = "ALL",
) -> HTMLResponse:
    """Render the full Jinja2 + HTMX + Chart.js operator dashboard."""
    ctx = await _load_dashboard_context(session, graph, archetype=archetype)
    return templates.TemplateResponse(request, "dashboard.html", ctx)


@router.get("/ui/partials/portfolios/{portfolio_id}", response_class=HTMLResponse)
async def portfolio_detail_partial(
    request: Request,
    portfolio_id: int,
    session: DbSession,
) -> HTMLResponse:
    """Render HTMX partial detail view for a single portfolio's holdings and mandate."""
    row = (
        await session.execute(
            select(Client, Portfolio)
            .join(Portfolio, Portfolio.client_id == Client.id)
            .where(Portfolio.id == portfolio_id)
        )
    ).first()
    if row is None:
        return HTMLResponse("<p class='muted'>Portfolio not found.</p>", status_code=404)

    client, portfolio = row[0], row[1]
    profile = await session.scalar(
        select(RiskProfile)
        .where(RiskProfile.client_id == client.id, RiskProfile.is_active.is_(True))
        .order_by(RiskProfile.version.desc())
    )
    cash_bal = 0.0
    if portfolio.cash_ledger_account_id is not None:
        cash_acct = await session.get(LedgerAccount, portfolio.cash_ledger_account_id)
        if cash_acct is not None:
            cash_bal = float(cash_acct.balance)

    holdings = (
        await session.scalars(
            select(Holding)
            .where(Holding.portfolio_id == portfolio_id)
            .order_by(Holding.current_weight.desc())
        )
    ).all()

    return templates.TemplateResponse(
        request,
        "partials/portfolio_detail.html",
        {
            "client": client,
            "portfolio": portfolio,
            "profile": profile,
            "cash_bal": cash_bal,
            "holdings": holdings,
        },
    )


@router.get("/ui/partials/compliance", response_class=HTMLResponse)
async def compliance_log_partial(
    request: Request,
    session: DbSession,
    verdict: Annotated[str, Query()] = "ALL",
) -> HTMLResponse:
    """Render filtered compliance decisions table via HTMX."""
    stmt = (
        select(ComplianceDecision, Client.external_code)
        .join(Portfolio, Portfolio.id == ComplianceDecision.portfolio_id)
        .join(Client, Client.id == Portfolio.client_id)
        .order_by(ComplianceDecision.id.desc())
        .limit(30)
    )
    if verdict in {"PASS", "REJECT", "ESCALATE_HITL"}:
        stmt = stmt.where(ComplianceDecision.verdict == verdict)
    rows = (await session.execute(stmt)).all()
    decisions = [
        {
            "id": d.id,
            "external_code": ext_code,
            "verdict": d.verdict,
            "rule_ids": ", ".join(d.rule_ids or []),
            "policy_version": d.policy_version,
            "reason": d.reason,
        }
        for d, ext_code in rows
    ]
    return templates.TemplateResponse(
        request,
        "partials/compliance_log.html",
        {"recent_decisions": decisions, "verdict_filter": verdict},
    )


@router.get("/ui/partials/approvals", response_class=HTMLResponse)
async def approvals_queue_partial(
    request: Request,
    session: DbSession,
    graph: CompiledGraph,
) -> HTMLResponse:
    """Render pending HITL approval queue partial."""
    pending = await list_pending_approvals_from_db(session, graph)
    return templates.TemplateResponse(
        request,
        "partials/approvals_queue.html",
        {"pending_approvals": pending, "status_banner": None},
    )


@router.post("/ui/approvals/demo-interrupt", response_class=HTMLResponse)
async def ui_trigger_demo_interrupt(
    request: Request,
    session: DbSession,
    graph: CompiledGraph,
    external_code: Annotated[str, Query()] = "ACCT_0001",
) -> HTMLResponse:
    """Create a real PG18 HITL interrupt and refresh the approvals queue partial."""
    raw_body = (await request.body()).decode("utf-8", errors="ignore")
    parsed = parse_qs(raw_body)
    acct_code = parsed.get("external_code", [external_code])[0]
    item = await trigger_demo_hitl_interrupt(
        external_code=acct_code,
        session=session,
        graph=graph,
    )
    pending = await list_pending_approvals_from_db(session, graph)
    return templates.TemplateResponse(
        request,
        "partials/approvals_queue.html",
        {
            "pending_approvals": pending,
            "status_banner": f"Created HITL interrupt {item.thread_id} for {item.external_code}.",
        },
    )


@router.post("/ui/approvals/{thread_id}/resume", response_class=HTMLResponse)
async def ui_resume_approval(
    request: Request,
    thread_id: str,
    session: DbSession,
    graph: CompiledGraph,
    approved: Annotated[bool, Query()] = False,
    reviewer: Annotated[str, Query()] = "dashboard_operator",
) -> HTMLResponse:
    """Resume a pending HITL approval from the HTMX operator queue."""
    raw_body = (await request.body()).decode("utf-8", errors="ignore")
    parsed = parse_qs(raw_body)
    approved_val = (
        parsed["approved"][0].lower() == "true" if "approved" in parsed else approved
    )
    reviewer_val = parsed.get("reviewer", [reviewer])[0]
    res = await resume_hitl_thread(
        thread_id=thread_id,
        body=ApprovalResumeRequest(
            approved=approved_val, reviewer=reviewer_val, notes="UI operator action"
        ),
        session=session,
        graph=graph,
    )
    pending = await list_pending_approvals_from_db(session, graph)
    return templates.TemplateResponse(
        request,
        "partials/approvals_queue.html",
        {
            "pending_approvals": pending,
            "status_banner": (
                f"Thread {res.thread_id} resolved (approved={res.approved}, "
                f"status={res.execution_status}, orders={len(res.executed_order_keys)})."
            ),
        },
    )


@router.get("/ui/partials/audit-verify", response_class=HTMLResponse)
async def ui_verify_audit_chain(
    request: Request,
    session: DbSession,
    account_id: Annotated[str, Query()] = "ACCT_0001",
) -> HTMLResponse:
    """Verify an account's SHA-256 hash chain live via HTMX."""
    res = await verify_account_chain(session, account_id)
    events = (
        await session.scalars(
            select(AuditEvent)
            .where(AuditEvent.account_chain_key == account_id)
            .order_by(AuditEvent.seq_no.desc())
            .limit(10)
        )
    ).all()
    return templates.TemplateResponse(
        request,
        "partials/audit_result.html",
        {"result": res, "events": events},
    )
