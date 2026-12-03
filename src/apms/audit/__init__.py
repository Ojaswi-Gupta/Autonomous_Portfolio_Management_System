"""Append-only SHA-256 hash-chained audit logging and chain integrity verifier."""

from apms.audit.hash_chain import (
    GENESIS_PREV_HASH,
    append_audit_event,
    canonical_json,
    compute_event_hash,
)
from apms.audit.verifier import (
    AccountVerificationResult,
    TamperFailure,
    TamperFailureType,
    verify_account_chain,
    verify_all_accounts,
)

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
