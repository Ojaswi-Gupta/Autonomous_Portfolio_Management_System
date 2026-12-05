"""Shared fleet overview, compliance log, and market benchmark JSON endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from apms.api.deps import CompiledGraph, DbSession
from apms.api.routes.approvals import list_pending_approvals_from_db
from apms.api.schemas import (
    BenchmarkPoint,
    ComplianceLogResponse,
    FleetComplianceDecisionItem,
    OverviewArchetypeItem,
    OverviewResponse,
)
from apms.audit.verifier import verify_all_accounts
from apms.db.models import (
    Client,
    ComplianceDecision,
    MarketPrice,
    Order,
    Portfolio,
)

router = APIRouter(prefix="/api/v1", tags=["overview"])


async def fetch_fleet_overview_stats(
    session: AsyncSession,
    graph: Any,
) -> dict[str, Any]:
    """Compute fleet KPIs, archetype breakdowns, and normalized benchmark telemetry."""
    all_rows = (
        await session.execute(
            select(Client.archetype, Portfolio.nav, Portfolio.current_drawdown).join(
                Portfolio, Portfolio.client_id == Client.id
            )
        )
    ).all()

    arch_stats: dict[str, dict[str, Any]] = {}
    fleet_nav = 0.0
    for arch, nav_val, dd_val in all_rows:
        n_f = float(nav_val)
        d_f = float(dd_val)
        fleet_nav += n_f
        bucket = arch_stats.setdefault(
            arch,
            {"archetype": arch, "accounts": 0, "total_nav": 0.0, "max_dd": 0.0},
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
    pending_approvals = await list_pending_approvals_from_db(session, graph)

    px_rows = (
        await session.execute(
            select(
                MarketPrice.trading_day,
                MarketPrice.trade_date,
                MarketPrice.asset_code,
                MarketPrice.close_price,
                MarketPrice.source,
            )
            .where(MarketPrice.asset_code.in_(["LARGE_CAP", "GSEC"]))
            .order_by(MarketPrice.trading_day.asc())
        )
    ).all()

    by_day: dict[int, dict[str, Any]] = {}
    market_source = "none"
    for t_day, t_date, code, px_val, src in px_rows:
        if market_source == "none" and src:
            market_source = str(src)
        slot = by_day.setdefault(t_day, {"date": t_date.isoformat()})
        slot[code] = float(px_val)

    sorted_days = sorted(by_day.keys())
    trading_days = len(sorted_days)
    benchmark_series: list[BenchmarkPoint] = []
    if sorted_days:
        first_slot = by_day[sorted_days[0]]
        spy0 = first_slot.get("LARGE_CAP", 100.0) or 100.0
        gsec0 = first_slot.get("GSEC", 100.0) or 100.0
        step = max(1, len(sorted_days) // 60)
        picked_indices = set(range(0, len(sorted_days), step))
        picked_indices.add(len(sorted_days) - 1)
        for idx in sorted(picked_indices):
            d_num = sorted_days[idx]
            slot = by_day[d_num]
            spy_norm = round(100.0 * (slot.get("LARGE_CAP", spy0) / spy0), 2)
            gsec_norm = 100.0 * (slot.get("GSEC", gsec0) / gsec0)
            bal_norm = round(0.6 * spy_norm + 0.4 * gsec_norm, 2)
            benchmark_series.append(
                BenchmarkPoint(
                    day=d_num,
                    trade_date=slot["date"],
                    spy_norm=spy_norm,
                    balanced_norm=bal_norm,
                )
            )

    return {
        "fleet_nav": fleet_nav,
        "total_accounts": len(all_rows),
        "orders_count": orders_count,
        "compliance_breaches": compliance_breaches,
        "unbalanced_tx": unbalanced_tx,
        "intact_chains": intact_chains,
        "total_chains": len(chains),
        "pending_approvals": pending_approvals,
        "pending_approvals_count": len(pending_approvals),
        "archetype_list": archetype_list,
        "market_source": market_source,
        "trading_days": trading_days,
        "benchmark_series": benchmark_series,
    }


@router.get("/overview", response_model=OverviewResponse)
async def get_fleet_overview(
    session: DbSession,
    graph: CompiledGraph,
) -> OverviewResponse:
    """Return aggregated fleet KPIs, archetype allocations, and benchmark curve."""
    data = await fetch_fleet_overview_stats(session, graph)
    return OverviewResponse(
        fleet_nav=data["fleet_nav"],
        total_accounts=data["total_accounts"],
        orders_count=data["orders_count"],
        compliance_breaches=data["compliance_breaches"],
        unbalanced_tx=data["unbalanced_tx"],
        intact_chains=data["intact_chains"],
        total_chains=data["total_chains"],
        pending_approvals_count=data["pending_approvals_count"],
        market_source=data["market_source"],
        trading_days=data["trading_days"],
        archetypes=[OverviewArchetypeItem(**a) for a in data["archetype_list"]],
        benchmark_series=data["benchmark_series"],
    )


@router.get("/compliance/decisions", response_model=ComplianceLogResponse)
async def list_compliance_decisions(
    session: DbSession,
    verdict: Annotated[str, Query()] = "ALL",
    limit: Annotated[int, Query(ge=1, le=200)] = 40,
) -> ComplianceLogResponse:
    """Return recent fleet compliance gate decisions optionally filtered by verdict."""
    stmt = (
        select(ComplianceDecision, Client.external_code)
        .join(Portfolio, Portfolio.id == ComplianceDecision.portfolio_id)
        .join(Client, Client.id == Portfolio.client_id)
        .order_by(ComplianceDecision.id.desc())
        .limit(limit)
    )
    if verdict and verdict != "ALL":
        stmt = stmt.where(ComplianceDecision.verdict == verdict)
    rows = (await session.execute(stmt)).all()
    return ComplianceLogResponse(
        decisions=[
            FleetComplianceDecisionItem(
                id=d.id,
                external_code=ext_code,
                verdict=d.verdict,
                rule_ids=list(d.rule_ids or []),
                policy_version=d.policy_version,
                reason=d.reason,
                created_at=d.created_at,
            )
            for d, ext_code in rows
        ]
    )
