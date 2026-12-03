"""Client suitability profiles, account generators, and deterministic SEBI/FINRA gate."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from apms.compliance.risk_profile import (
    ARCHETYPE_BASELINES,
    ArchetypeBaseline,
    ClientArchetype,
    ClientMandate,
    check_sebi_pre_advice,
)
from apms.compliance.rules import (
    FINRA_MAX_ANNUAL_TURNOVER,
    FINRA_MAX_COST_TO_EQUITY,
    FINRA_MIN_DRIFT_DEADBAND,
    POLICY_VERSION,
    ComplianceStatus,
    ComplianceVerdict,
    ProposedOrderCheck,
    evaluate_compliance,
    has_active_mandate_breach,
    persist_compliance_decision,
)

if TYPE_CHECKING:
    from apms.compliance.profiles import (
        GeneratedClientSpec,
        apply_mid_horizon_profile_event,
        generate_client_specs,
        load_client_mandates,
        seed_client_accounts,
    )

_LAZY_PROFILE_EXPORTS = {
    "GeneratedClientSpec",
    "apply_mid_horizon_profile_event",
    "generate_client_specs",
    "load_client_mandates",
    "seed_client_accounts",
}


def __getattr__(name: str) -> Any:
    if name in _LAZY_PROFILE_EXPORTS:
        from apms.compliance import profiles

        return getattr(profiles, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ARCHETYPE_BASELINES",
    "ArchetypeBaseline",
    "ClientArchetype",
    "ClientMandate",
    "ComplianceStatus",
    "ComplianceVerdict",
    "FINRA_MAX_ANNUAL_TURNOVER",
    "FINRA_MAX_COST_TO_EQUITY",
    "FINRA_MIN_DRIFT_DEADBAND",
    "GeneratedClientSpec",
    "POLICY_VERSION",
    "ProposedOrderCheck",
    "apply_mid_horizon_profile_event",
    "check_sebi_pre_advice",
    "evaluate_compliance",
    "generate_client_specs",
    "has_active_mandate_breach",
    "load_client_mandates",
    "persist_compliance_decision",
    "seed_client_accounts",
]
