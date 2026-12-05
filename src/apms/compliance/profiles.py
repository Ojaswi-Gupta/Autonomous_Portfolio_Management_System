"""Parameterized 50/500 client account generator, PG18 seeder, and mid-horizon events."""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apms.audit import append_audit_event
from apms.compliance.risk_profile import (
    ARCHETYPE_BASELINES,
    ClientArchetype,
    ClientMandate,
)
from apms.db.ledger import PostingSpec, post_balanced_transaction, quantize_decimal
from apms.db.models import Client, LedgerAccount, Portfolio, RiskProfile
from apms.db.session import create_engine, create_session_factory

_ARCHETYPE_ORDER: tuple[ClientArchetype, ...] = (
    ClientArchetype.CONSERVATIVE,
    ClientArchetype.MODERATE,
    ClientArchetype.GROWTH,
    ClientArchetype.AGGRESSIVE,
    ClientArchetype.ESG_INSTITUTIONAL,
)

_OPTIONAL_RESTRICTIONS: tuple[str, ...] = ("GOLD", "REIT_INVIT", "INTL_EQ")


@dataclass(frozen=True, slots=True)
class GeneratedClientSpec:
    """Deterministic individual client configuration derived from an archetype."""

    external_code: str
    name: str
    archetype: ClientArchetype
    aum_initial: Decimal
    risk_aversion: float
    max_equity: float
    min_cash: float
    max_single: float
    allow_hy: bool
    esg_only: bool
    max_fi_duration: float
    max_drawdown: float
    restricted_tickers: tuple[str, ...]
    assessed_at: datetime
    expires_at: datetime


def generate_client_specs(
    count: int = 50,
    seed: int = 42,
    as_of: datetime | None = None,
) -> list[GeneratedClientSpec]:
    """Generate ``count`` heterogeneous client specs evenly across all 5 archetypes."""
    if count < 1:
        raise ValueError(f"count must be >= 1, got {count}")

    rng = np.random.default_rng(seed)
    base_dt = as_of or datetime(2024, 1, 2, 9, 30, tzinfo=UTC)
    specs: list[GeneratedClientSpec] = []

    for idx in range(count):
        archetype = _ARCHETYPE_ORDER[idx % len(_ARCHETYPE_ORDER)]
        base = ARCHETYPE_BASELINES[archetype]

        raw_aum = float(rng.uniform(base.aum_range[0], base.aum_range[1]))
        rounded_aum = round(raw_aum / 1000.0) * 1000.0
        aum_dec = quantize_decimal(Decimal(str(rounded_aum)))

        # Subtle individual variations bounded safely inside feasible suitability envelopes
        eq_adj = float(rng.choice([-0.02, 0.0, 0.02]))
        dur_adj = float(rng.choice([-0.25, 0.0, 0.25]))
        single_adj = float(rng.choice([-0.02, 0.0, 0.02]))

        max_equity = round(float(np.clip(base.max_equity + eq_adj, 0.15, 0.92)), 4)
        max_fi_duration = round(float(np.clip(base.max_fi_duration + dur_adj, 4.0, 8.5)), 4)
        max_single = round(float(np.clip(base.max_single + single_adj, 0.22, 0.35)), 4)

        restricted: tuple[str, ...] = ()
        if idx % 4 == 1:
            choice = str(rng.choice(_OPTIONAL_RESTRICTIONS))
            restricted = (choice,)

        # Stagger initial assessment slightly backwards (0-14 days) for realistic renewal dates
        stagger_days = int(rng.integers(0, 15))
        assessed_at = base_dt - timedelta(days=stagger_days)
        expires_at = assessed_at + timedelta(days=365)

        specs.append(
            GeneratedClientSpec(
                external_code=f"ACCT_{idx + 1:04d}",
                name=f"Client {idx + 1:04d} ({archetype.value})",
                archetype=archetype,
                aum_initial=aum_dec,
                risk_aversion=base.risk_aversion,
                max_equity=max_equity,
                min_cash=base.min_cash,
                max_single=max_single,
                allow_hy=base.allow_hy,
                esg_only=base.esg_only,
                max_fi_duration=max_fi_duration,
                max_drawdown=base.max_drawdown,
                restricted_tickers=restricted,
                assessed_at=assessed_at,
                expires_at=expires_at,
            )
        )

    return specs


async def _get_or_create_system_account(
    session: AsyncSession,
    *,
    account_code: str,
    account_type: str,
    allow_overdraft: bool,
) -> LedgerAccount:
    existing = await session.scalar(
        select(LedgerAccount).where(LedgerAccount.account_code == account_code)
    )
    if existing is not None:
        return existing
    acct = LedgerAccount(
        portfolio_id=None,
        account_code=account_code,
        account_type=account_type,
        currency="USD",
        balance=Decimal("0.00000000"),
        allow_overdraft=allow_overdraft,
    )
    session.add(acct)
    await session.flush()
    return acct


async def onboard_client_from_spec(
    session: AsyncSession,
    spec: GeneratedClientSpec,
    *,
    equity_acct_id: int | None = None,
    actor: str = "apms.compliance.profiles",
) -> tuple[Client, Portfolio, RiskProfile]:
    """Create a client, versioned risk profile, cash ledger, portfolio, and genesis audit event."""
    if equity_acct_id is None:
        equity_acct = await _get_or_create_system_account(
            session,
            account_code="SYSTEM:EQUITY_CAPITAL",
            account_type="EQUITY",
            allow_overdraft=True,
        )
        await _get_or_create_system_account(
            session,
            account_code="SYSTEM:FEE_CLEARING",
            account_type="FEE",
            allow_overdraft=True,
        )
        equity_acct_id = equity_acct.id

    client = Client(
        external_code=spec.external_code,
        name=spec.name,
        archetype=spec.archetype.value,
        aum_initial=spec.aum_initial,
        consent_signed=True,
        consent_signed_at=spec.assessed_at,
        advisory_agreement_signed=True,
        restricted_tickers=list(spec.restricted_tickers),
        status="ACTIVE",
    )
    session.add(client)
    await session.flush()

    profile = RiskProfile(
        client_id=client.id,
        version=1,
        risk_aversion=quantize_decimal(spec.risk_aversion),
        max_equity=quantize_decimal(spec.max_equity),
        min_cash=quantize_decimal(spec.min_cash),
        max_single=quantize_decimal(spec.max_single),
        allow_hy=spec.allow_hy,
        esg_only=spec.esg_only,
        max_fi_duration=quantize_decimal(spec.max_fi_duration),
        max_drawdown=quantize_decimal(spec.max_drawdown),
        assessed_at=spec.assessed_at,
        expires_at=spec.expires_at,
        is_active=True,
    )
    session.add(profile)

    portfolio = Portfolio(
        client_id=client.id,
        nav=spec.aum_initial,
        peak_nav=spec.aum_initial,
        current_drawdown=Decimal("0.00000000"),
        annualized_turnover=Decimal("0.00000000"),
        cumulative_cost_ratio=Decimal("0.00000000"),
        status="ACTIVE",
    )
    session.add(portfolio)
    await session.flush()

    cash_acct = LedgerAccount(
        portfolio_id=portfolio.id,
        account_code=f"CASH:{spec.external_code}",
        account_type="CASH",
        currency="USD",
        balance=Decimal("0.00000000"),
        allow_overdraft=False,
    )
    session.add(cash_acct)
    await session.flush()
    portfolio.cash_ledger_account_id = cash_acct.id

    await post_balanced_transaction(
        session,
        source="client_seed",
        idempotency_key=f"seed:fund:{spec.external_code}",
        description=f"Initial funding for {spec.external_code}",
        postings=[
            PostingSpec(equity_acct_id, "CREDIT", spec.aum_initial),
            PostingSpec(cash_acct.id, "DEBIT", spec.aum_initial),
        ],
    )

    await append_audit_event(
        session,
        account_chain_key=spec.external_code,
        event_type="CLIENT_ONBOARDED",
        actor=actor,
        payload={
            "external_code": spec.external_code,
            "archetype": spec.archetype.value,
            "aum_initial": spec.aum_initial,
            "max_equity": quantize_decimal(spec.max_equity),
            "min_cash": quantize_decimal(spec.min_cash),
            "max_fi_duration": quantize_decimal(spec.max_fi_duration),
            "esg_only": spec.esg_only,
            "restricted_tickers": list(spec.restricted_tickers),
        },
        created_at=spec.assessed_at,
    )
    return client, portfolio, profile


async def seed_client_accounts(
    session: AsyncSession,
    *,
    count: int = 50,
    seed: int = 42,
    as_of: datetime | None = None,
) -> int:
    """Idempotently seed client accounts, risk profiles, portfolios, and funded ledgers."""
    specs = generate_client_specs(count=count, seed=seed, as_of=as_of)

    equity_acct = await _get_or_create_system_account(
        session,
        account_code="SYSTEM:EQUITY_CAPITAL",
        account_type="EQUITY",
        allow_overdraft=True,
    )
    await _get_or_create_system_account(
        session,
        account_code="SYSTEM:FEE_CLEARING",
        account_type="FEE",
        allow_overdraft=True,
    )

    existing_codes = set(
        (await session.scalars(select(Client.external_code))).all()
    )

    created_count = 0
    for spec in specs:
        if spec.external_code in existing_codes:
            continue
        await onboard_client_from_spec(
            session,
            spec,
            equity_acct_id=equity_acct.id,
            actor="apms.compliance.profiles",
        )
        created_count += 1

    await session.flush()
    return created_count


async def apply_mid_horizon_profile_event(
    session: AsyncSession,
    *,
    external_code: str,
    new_archetype: ClientArchetype,
    as_of: datetime,
    reason: str,
    esg_only_override: bool | None = None,
) -> RiskProfile:
    """Apply a mid-horizon risk-profile downgrade/update and record an audit event."""
    client = await session.scalar(select(Client).where(Client.external_code == external_code))
    if client is None:
        raise ValueError(f"Unknown client external_code: {external_code!r}")

    current = await session.scalar(
        select(RiskProfile)
        .where(RiskProfile.client_id == client.id, RiskProfile.is_active.is_(True))
        .order_by(RiskProfile.version.desc())
    )
    next_version = (current.version + 1) if current is not None else 1
    if current is not None:
        current.is_active = False

    base = ARCHETYPE_BASELINES[new_archetype]
    esg_only = base.esg_only if esg_only_override is None else esg_only_override

    updated = RiskProfile(
        client_id=client.id,
        version=next_version,
        risk_aversion=quantize_decimal(base.risk_aversion),
        max_equity=quantize_decimal(base.max_equity),
        min_cash=quantize_decimal(base.min_cash),
        max_single=quantize_decimal(base.max_single),
        allow_hy=base.allow_hy,
        esg_only=esg_only,
        max_fi_duration=quantize_decimal(base.max_fi_duration),
        max_drawdown=quantize_decimal(base.max_drawdown),
        assessed_at=as_of,
        expires_at=as_of + timedelta(days=365),
        is_active=True,
    )
    client.archetype = new_archetype.value
    client.consent_signed = True
    client.consent_signed_at = as_of
    session.add(updated)
    await session.flush()

    await append_audit_event(
        session,
        account_chain_key=external_code,
        event_type="RISK_PROFILE_UPDATED",
        actor="apms.compliance.profiles",
        payload={
            "external_code": external_code,
            "version": next_version,
            "new_archetype": new_archetype.value,
            "esg_only": esg_only,
            "reason": reason,
        },
        created_at=as_of,
    )
    return updated


async def load_client_mandates(session: AsyncSession) -> list[ClientMandate]:
    """Load all active client mandates from PostgreSQL ordered by external_code."""
    stmt = (
        select(Client, Portfolio, RiskProfile)
        .join(Portfolio, Portfolio.client_id == Client.id)
        .join(
            RiskProfile,
            (RiskProfile.client_id == Client.id) & (RiskProfile.is_active.is_(True)),
        )
        .order_by(Client.external_code.asc())
    )
    rows = (await session.execute(stmt)).all()
    mandates: list[ClientMandate] = []
    for client, portfolio, profile in rows:
        mandates.append(
            ClientMandate(
                client_id=client.id,
                portfolio_id=portfolio.id,
                external_code=client.external_code,
                archetype=ClientArchetype(client.archetype),
                consent_signed=client.consent_signed,
                advisory_agreement_signed=client.advisory_agreement_signed,
                assessed_at=profile.assessed_at,
                expires_at=profile.expires_at,
                restricted_tickers=tuple(client.restricted_tickers or ()),
                risk_aversion=float(profile.risk_aversion),
                max_equity=float(profile.max_equity),
                min_cash=float(profile.min_cash),
                max_single=float(profile.max_single),
                allow_hy=bool(profile.allow_hy),
                esg_only=bool(profile.esg_only),
                max_fi_duration=float(profile.max_fi_duration),
                max_drawdown=float(profile.max_drawdown),
            )
        )
    return mandates


async def _cli_seed(count: int, seed: int) -> int:
    engine = create_engine()
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session:
            created = await seed_client_accounts(session, count=count, seed=seed)
            await session.commit()
            mandates = await load_client_mandates(session)
    finally:
        await engine.dispose()

    print(f"[OK] Seeded {created} new accounts (total active mandates: {len(mandates)})")
    return len(mandates)


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed APMS client profiles and portfolios.")
    parser.add_argument(
        "--seed-accounts",
        type=int,
        default=50,
        help="Number of heterogeneous client accounts to seed.",
    )
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed.")
    args = parser.parse_args()
    asyncio.run(_cli_seed(args.seed_accounts, args.seed))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
