"""Client suitability archetypes, mandate parameters, and SEBI IA pre-advice validation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum


class ClientArchetype(StrEnum):
    """Five heterogeneous client portfolio suitability archetypes."""

    CONSERVATIVE = "CONSERVATIVE"
    MODERATE = "MODERATE"
    GROWTH = "GROWTH"
    AGGRESSIVE = "AGGRESSIVE"
    ESG_INSTITUTIONAL = "ESG_INSTITUTIONAL"


@dataclass(frozen=True, slots=True)
class ArchetypeBaseline:
    """Baseline quantitative risk & mandate bounds per archetype."""

    archetype: ClientArchetype
    risk_aversion: float
    max_equity: float
    min_cash: float
    max_single: float
    allow_hy: bool
    esg_only: bool
    max_fi_duration: float
    max_drawdown: float
    aum_range: tuple[float, float]


ARCHETYPE_BASELINES: dict[ClientArchetype, ArchetypeBaseline] = {
    ClientArchetype.CONSERVATIVE: ArchetypeBaseline(
        archetype=ClientArchetype.CONSERVATIVE,
        risk_aversion=8.0,
        max_equity=0.20,
        min_cash=0.10,
        max_single=0.25,
        allow_hy=False,
        esg_only=False,
        max_fi_duration=5.0,
        max_drawdown=0.08,
        aum_range=(350_000.0, 2_500_000.0),
    ),
    ClientArchetype.MODERATE: ArchetypeBaseline(
        archetype=ClientArchetype.MODERATE,
        risk_aversion=4.0,
        max_equity=0.50,
        min_cash=0.05,
        max_single=0.25,
        allow_hy=False,
        esg_only=False,
        max_fi_duration=6.0,
        max_drawdown=0.15,
        aum_range=(500_000.0, 5_000_000.0),
    ),
    ClientArchetype.GROWTH: ArchetypeBaseline(
        archetype=ClientArchetype.GROWTH,
        risk_aversion=2.0,
        max_equity=0.80,
        min_cash=0.03,
        max_single=0.25,
        allow_hy=True,
        esg_only=False,
        max_fi_duration=7.0,
        max_drawdown=0.22,
        aum_range=(750_000.0, 8_000_000.0),
    ),
    ClientArchetype.AGGRESSIVE: ArchetypeBaseline(
        archetype=ClientArchetype.AGGRESSIVE,
        risk_aversion=1.2,
        max_equity=0.90,
        min_cash=0.02,
        max_single=0.30,
        allow_hy=True,
        esg_only=False,
        max_fi_duration=8.0,
        max_drawdown=0.30,
        aum_range=(1_000_000.0, 12_000_000.0),
    ),
    ClientArchetype.ESG_INSTITUTIONAL: ArchetypeBaseline(
        archetype=ClientArchetype.ESG_INSTITUTIONAL,
        risk_aversion=5.0,
        max_equity=0.45,
        min_cash=0.08,
        max_single=0.25,
        allow_hy=False,
        esg_only=True,
        max_fi_duration=5.5,
        max_drawdown=0.12,
        aum_range=(2_500_000.0, 25_000_000.0),
    ),
}


@dataclass(frozen=True, slots=True)
class ClientMandate:
    """Resolved client advisory mandate & suitability constraints for a portfolio."""

    client_id: int
    portfolio_id: int
    external_code: str
    archetype: ClientArchetype
    consent_signed: bool
    advisory_agreement_signed: bool
    assessed_at: datetime
    expires_at: datetime
    restricted_tickers: tuple[str, ...]
    risk_aversion: float
    max_equity: float
    min_cash: float
    max_single: float
    allow_hy: bool
    esg_only: bool
    max_fi_duration: float
    max_drawdown: float


def check_sebi_pre_advice(
    mandate: ClientMandate,
    as_of: datetime,
    *,
    max_profile_age_days: int = 365,
) -> list[tuple[str, str]]:
    """Validate SEBI IA pre-advice consent, signed agreement, and 365-day renewal window."""
    violations: list[tuple[str, str]] = []
    ref_dt = as_of.astimezone(UTC) if as_of.tzinfo is not None else as_of.replace(tzinfo=UTC)
    assessed = (
        mandate.assessed_at.astimezone(UTC)
        if mandate.assessed_at.tzinfo is not None
        else mandate.assessed_at.replace(tzinfo=UTC)
    )
    expires = (
        mandate.expires_at.astimezone(UTC)
        if mandate.expires_at.tzinfo is not None
        else mandate.expires_at.replace(tzinfo=UTC)
    )

    if not mandate.consent_signed:
        violations.append(("SEBI_CONSENT_MISSING", "Client risk assessment consent is not signed."))
    if not mandate.advisory_agreement_signed:
        violations.append(
            ("SEBI_AGREEMENT_MISSING", "Signed investment advisory agreement is missing.")
        )

    profile_age = ref_dt - assessed
    if profile_age > timedelta(days=max_profile_age_days) or ref_dt > expires:
        violations.append(
            (
                "SEBI_PROFILE_EXPIRED",
                f"Risk profile age ({profile_age.days}d) exceeds {max_profile_age_days}d "
                f"or passed expiry {expires.date().isoformat()}.",
            )
        )

    return violations
