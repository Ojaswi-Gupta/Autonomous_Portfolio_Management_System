"""Append-only SHA-256 hash-chained audit logging and chain integrity verifier."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from apms.audit.hash_chain import (
    GENESIS_PREV_HASH,
    append_audit_event,
    canonical_json,
    compute_event_hash,
)

if TYPE_CHECKING:
    from apms.audit.verifier import (
        AccountVerificationResult,
        TamperFailure,
        TamperFailureType,
        verify_account_chain,
        verify_all_accounts,
    )

_LAZY_VERIFIER_EXPORTS = {
    "AccountVerificationResult",
    "TamperFailure",
    "TamperFailureType",
    "verify_account_chain",
    "verify_all_accounts",
}


def __getattr__(name: str) -> Any:
    if name in _LAZY_VERIFIER_EXPORTS:
        from apms.audit import verifier

        return getattr(verifier, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "AccountVerificationResult",
    "GENESIS_PREV_HASH",
    "TamperFailure",
    "TamperFailureType",
    "append_audit_event",
    "canonical_json",
    "compute_event_hash",
    "verify_account_chain",
    "verify_all_accounts",
]
