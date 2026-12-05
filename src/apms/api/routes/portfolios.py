"""Portfolio fleet, holdings, and compliance/order metrics endpoints."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apms.api.deps import DbSession
from apms.api.schemas import (
    ArchetypeAggregate,
    ClientOnboardRequest,
    ClientOnboardResponse,
    ComplianceDecisionItem,
    HoldingItem,
    OrderSummaryItem,
    PortfolioHoldingsResponse,
    PortfolioListResponse,
    PortfolioMetricsResponse,
    PortfolioSummary,
    RiskProfileSnapshot,
)
from apms.compliance.profiles import GeneratedClientSpec, onboard_client_from_spec
from apms.compliance.risk_profile import ARCHETYPE_BASELINES, ClientArchetype
from apms.db.ledger import quantize_decimal
from apms.db.models import (
    Client,
    ComplianceDecision,
    Holding,
    LedgerAccount,
    Order,
    Portfolio,
    RiskProfile,
)
from apms.market.universe import ASSET_CODES

router = APIRouter(prefix="/api/v1/portfolios", tags=["portfolios"])


def _to_portfolio_summary(client: Client, portfolio: Portfolio) -> PortfolioSummary:
    return PortfolioSummary(
        id=portfolio.id,
        external_code=client.external_code,
        name=client.name,
        archetype=client.archetype,
        nav=float(portfolio.nav),
        peak_nav=float(portfolio.peak_nav),
        current_drawdown=float(portfolio.current_drawdown),
        annualized_turnover=float(portfolio.annualized_turnover),
        cumulative_cost_ratio=float(portfolio.cumulative_cost_ratio),
        status=portfolio.status,
    )


async def _load_portfolio_or_404(
    session: AsyncSession, portfolio_id: int
) -> tuple[Client, Portfolio]:
    stmt = (
        select(Client, Portfolio)
        .join(Portfolio, Portfolio.client_id == Client.id)
        .where(Portfolio.id == portfolio_id)
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Portfolio id={portfolio_id} not found.",
        )
    return row[0], row[1]


@router.get("", response_model=PortfolioListResponse)
async def list_portfolios(
    session: DbSession,
) -> PortfolioListResponse:
    """List all managed client portfolios and fleet archetype aggregates."""
    stmt = (
        select(Client, Portfolio)
        .join(Portfolio, Portfolio.client_id == Client.id)
        .order_by(Portfolio.id.asc())
    )
    rows = (await session.execute(stmt)).all()
    summaries = [_to_portfolio_summary(c, p) for c, p in rows]

    grouped: dict[str, list[PortfolioSummary]] = {}
    for s in summaries:
        grouped.setdefault(s.archetype, []).append(s)

    archetypes = [
        ArchetypeAggregate(
            archetype=arch,
            accounts=len(items),
            total_nav=round(sum(i.nav for i in items), 2),
            mean_drawdown=round(sum(i.current_drawdown for i in items) / len(items), 6),
        )
        for arch, items in sorted(grouped.items())
    ]

    return PortfolioListResponse(
        total_accounts=len(summaries),
        fleet_nav=round(sum(s.nav for s in summaries), 2),
        archetypes=archetypes,
        portfolios=summaries,
    )


@router.get("/{portfolio_id}/holdings", response_model=PortfolioHoldingsResponse)
async def get_portfolio_holdings(
    portfolio_id: int,
    session: DbSession,
) -> PortfolioHoldingsResponse:
    """Return cash ledger balance and all asset holdings for a portfolio."""
    client, portfolio = await _load_portfolio_or_404(session, portfolio_id)
    cash_bal = 0.0
    if portfolio.cash_ledger_account_id is not None:
        cash_acct = await session.get(LedgerAccount, portfolio.cash_ledger_account_id)
        if cash_acct is not None:
            cash_bal = float(cash_acct.balance)

    holdings_rows = (
        await session.scalars(
            select(Holding)
            .where(Holding.portfolio_id == portfolio_id)
            .order_by(Holding.current_weight.desc(), Holding.asset_code.asc())
        )
    ).all()

    return PortfolioHoldingsResponse(
        portfolio=_to_portfolio_summary(client, portfolio),
        cash_balance=cash_bal,
        holdings=[
            HoldingItem(
                asset_code=h.asset_code,
                quantity=float(h.quantity),
                avg_cost_basis=float(h.avg_cost_basis),
                market_price=float(h.market_price),
                market_value=float(h.market_value),
                current_weight=float(h.current_weight),
            )
            for h in holdings_rows
        ],
    )


@router.get("/{portfolio_id}/metrics", response_model=PortfolioMetricsResponse)
async def get_portfolio_metrics(
    portfolio_id: int,
    session: DbSession,
) -> PortfolioMetricsResponse:
    """Return active suitability mandate, recent compliance decisions, and recent orders."""
    client, portfolio = await _load_portfolio_or_404(session, portfolio_id)
    profile = await session.scalar(
        select(RiskProfile)
        .where(RiskProfile.client_id == client.id, RiskProfile.is_active.is_(True))
        .order_by(RiskProfile.version.desc())
    )
    decisions = (
        await session.scalars(
            select(ComplianceDecision)
            .where(ComplianceDecision.portfolio_id == portfolio_id)
            .order_by(ComplianceDecision.id.desc())
            .limit(20)
        )
    ).all()
    orders = (
        await session.scalars(
            select(Order)
            .where(Order.portfolio_id == portfolio_id)
            .order_by(Order.id.desc())
            .limit(25)
        )
    ).all()

    return PortfolioMetricsResponse(
        portfolio=_to_portfolio_summary(client, portfolio),
        restricted_tickers=list(client.restricted_tickers or []),
        risk_profile=(
            RiskProfileSnapshot(
                version=profile.version,
                risk_aversion=float(profile.risk_aversion),
                max_equity=float(profile.max_equity),
                min_cash=float(profile.min_cash),
                max_single=float(profile.max_single),
                allow_hy=bool(profile.allow_hy),
                esg_only=bool(profile.esg_only),
                max_fi_duration=float(profile.max_fi_duration),
                max_drawdown=float(profile.max_drawdown),
                assessed_at=profile.assessed_at,
                expires_at=profile.expires_at,
            )
            if profile is not None
            else None
        ),
        recent_decisions=[
            ComplianceDecisionItem(
                id=d.id,
                cycle_id=d.cycle_id,
                verdict=d.verdict,
                rule_ids=list(d.rule_ids or []),
                policy_version=d.policy_version,
                reason=d.reason,
                created_at=d.created_at,
            )
            for d in decisions
        ],
        recent_orders=[
            OrderSummaryItem(
                id=o.id,
                cycle_id=o.cycle_id,
                asset_code=o.asset_code,
                side=o.side,
                quantity=float(o.quantity),
                filled_price=float(o.filled_price),
                notional=float(o.notional),
                slippage_fee=float(o.slippage_fee),
                brokerage_fee=float(o.brokerage_fee),
                idempotency_key=o.idempotency_key,
                status=o.status,
                created_at=o.created_at,
            )
            for o in orders
        ],
    )


@router.post(
    "/onboard",
    response_model=ClientOnboardResponse,
    status_code=status.HTTP_201_CREATED,
)
async def onboard_real_client(
    body: ClientOnboardRequest,
    session: DbSession,
) -> ClientOnboardResponse:
    """Onboard a custom client portfolio, mandate, cash ledger, and audit chain."""
    code = body.external_code.strip().upper()
    existing = await session.scalar(select(Client.id).where(Client.external_code == code))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Client code {code!r} already exists.",
        )

    restricted = tuple(t.strip().upper() for t in body.restricted_tickers if t.strip())
    unknown = [t for t in restricted if t not in ASSET_CODES]
    if unknown:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unknown asset ticker(s) in restricted_tickers: {unknown}",
        )

    archetype = ClientArchetype(body.archetype)
    base = ARCHETYPE_BASELINES[archetype]
    now_dt = datetime.now(UTC)
    aum_dec = quantize_decimal(body.initial_aum)
    spec = GeneratedClientSpec(
        external_code=code,
        name=body.name.strip(),
        archetype=archetype,
        aum_initial=aum_dec,
        risk_aversion=base.risk_aversion,
        max_equity=body.max_equity if body.max_equity is not None else base.max_equity,
        min_cash=body.min_cash if body.min_cash is not None else base.min_cash,
        max_single=body.max_single if body.max_single is not None else base.max_single,
        allow_hy=base.allow_hy,
        esg_only=body.esg_only if body.esg_only is not None else base.esg_only,
        max_fi_duration=(
            body.max_fi_duration
            if body.max_fi_duration is not None
            else base.max_fi_duration
        ),
        max_drawdown=body.max_drawdown if body.max_drawdown is not None else base.max_drawdown,
        restricted_tickers=restricted,
        assessed_at=now_dt,
        expires_at=now_dt + timedelta(days=365),
    )

    client, portfolio, profile = await onboard_client_from_spec(
        session,
        spec,
        actor="apms.api.portfolios.onboard",
    )
    await session.commit()

    return ClientOnboardResponse(
        portfolio=_to_portfolio_summary(client, portfolio),
        risk_profile=RiskProfileSnapshot(
            version=profile.version,
            risk_aversion=float(profile.risk_aversion),
            max_equity=float(profile.max_equity),
            min_cash=float(profile.min_cash),
            max_single=float(profile.max_single),
            allow_hy=bool(profile.allow_hy),
            esg_only=bool(profile.esg_only),
            max_fi_duration=float(profile.max_fi_duration),
            max_drawdown=float(profile.max_drawdown),
            assessed_at=profile.assessed_at,
            expires_at=profile.expires_at,
        ),
        cash_balance=float(aum_dec),
    )
