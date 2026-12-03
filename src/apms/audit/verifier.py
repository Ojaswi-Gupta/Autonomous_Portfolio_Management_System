"""Hash-chain integrity verifier classifying altered, deleted/reordered, and genesis tampering."""

from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apms.audit.hash_chain import (
    GENESIS_PREV_HASH,
    compute_event_hash,
    compute_payload_sha256,
)
from apms.db.models import AuditEvent
from apms.db.session import create_engine, create_session_factory


class TamperFailureType(StrEnum):
    """Exact classification of hash-chain integrity failures."""

    ALTERED_PAYLOAD = "ALTERED_PAYLOAD"
    DELETED_OR_REORDERED_EVENT = "DELETED_OR_REORDERED_EVENT"
    BROKEN_GENESIS_ANCHOR = "BROKEN_GENESIS_ANCHOR"


@dataclass(frozen=True, slots=True)
class TamperFailure:
    """Single detected integrity failure within an account audit chain."""

    account_chain_key: str
    seq_no: int
    failure_type: TamperFailureType
    detail: str


@dataclass(frozen=True, slots=True)
class AccountVerificationResult:
    """Verification outcome for a single account hash chain."""

    account_chain_key: str
    event_count: int
    intact: bool
    head_hash: str | None
    failures: list[TamperFailure]


def verify_events_sequence(
    account_chain_key: str,
    events: list[AuditEvent],
) -> AccountVerificationResult:
    """Pure verifier over an ordered sequence of AuditEvent records."""
    if not events:
        return AccountVerificationResult(
            account_chain_key=account_chain_key,
            event_count=0,
            intact=True,
            head_hash=None,
            failures=[],
        )

    failures: list[TamperFailure] = []
    expected_seq = 1
    expected_prev_hash = GENESIS_PREV_HASH

    for idx, row in enumerate(events):
        if idx == 0:
            if row.seq_no != 1 or row.prev_hash != GENESIS_PREV_HASH:
                failures.append(
                    TamperFailure(
                        account_chain_key=account_chain_key,
                        seq_no=row.seq_no,
                        failure_type=TamperFailureType.BROKEN_GENESIS_ANCHOR,
                        detail=(
                            f"Expected genesis seq_no=1 and prev_hash={GENESIS_PREV_HASH[:12]}..., "
                            f"got seq_no={row.seq_no}, prev_hash={row.prev_hash[:12]}..."
                        ),
                    )
                )
        else:
            if row.seq_no != expected_seq or row.prev_hash != expected_prev_hash:
                failures.append(
                    TamperFailure(
                        account_chain_key=account_chain_key,
                        seq_no=row.seq_no,
                        failure_type=TamperFailureType.DELETED_OR_REORDERED_EVENT,
                        detail=(
                            f"Expected seq_no={expected_seq} & prev_hash="
                            f"{expected_prev_hash[:12]}..., got seq_no={row.seq_no} & "
                            f"prev_hash={row.prev_hash[:12]}..."
                        ),
                    )
                )

        recomputed_payload_sha = compute_payload_sha256(row.payload_json)
        recomputed_event_hash = compute_event_hash(
            account_chain_key=row.account_chain_key,
            seq_no=row.seq_no,
            created_at_iso=row.created_at_iso,
            event_type=row.event_type,
            actor=row.actor,
            prev_hash=row.prev_hash,
            payload_sha256=recomputed_payload_sha,
        )
        if recomputed_payload_sha != row.payload_sha256 or recomputed_event_hash != row.event_hash:
            failures.append(
                TamperFailure(
                    account_chain_key=account_chain_key,
                    seq_no=row.seq_no,
                    failure_type=TamperFailureType.ALTERED_PAYLOAD,
                    detail=(
                        f"Hash mismatch at seq_no={row.seq_no}: stored event_hash="
                        f"{row.event_hash[:12]}..., recomputed={recomputed_event_hash[:12]}..."
                    ),
                )
            )

        expected_seq = row.seq_no + 1
        expected_prev_hash = row.event_hash

    return AccountVerificationResult(
        account_chain_key=account_chain_key,
        event_count=len(events),
        intact=len(failures) == 0,
        head_hash=events[-1].event_hash,
        failures=failures,
    )


async def verify_account_chain(
    session: AsyncSession,
    account_chain_key: str,
) -> AccountVerificationResult:
    """Load and verify the SHA-256 hash chain for a single account_chain_key."""
    stmt = (
        select(AuditEvent)
        .where(AuditEvent.account_chain_key == account_chain_key)
        .order_by(AuditEvent.seq_no.asc(), AuditEvent.id.asc())
    )
    events = list((await session.scalars(stmt)).all())
    return verify_events_sequence(account_chain_key, events)


async def verify_all_accounts(session: AsyncSession) -> list[AccountVerificationResult]:
    """Load and verify every distinct account_chain_key in audit_events."""
    keys_stmt = select(AuditEvent.account_chain_key).distinct().order_by(
        AuditEvent.account_chain_key.asc()
    )
    keys = list((await session.scalars(keys_stmt)).all())
    results: list[AccountVerificationResult] = []
    for key in keys:
        results.append(await verify_account_chain(session, key))
    return results


async def _cli_main(account_key: str | None, verify_all: bool) -> int:
    engine = create_engine()
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session:
            if verify_all or not account_key:
                results = await verify_all_accounts(session)
            else:
                results = [await verify_account_chain(session, account_key)]
    finally:
        await engine.dispose()

    broken = 0
    for res in results:
        status = "INTACT" if res.intact else "TAMPERED"
        print(
            f"[{status}] chain={res.account_chain_key} events={res.event_count} "
            f"head={res.head_hash[:12] if res.head_hash else 'NONE'}"
        )
        for failure in res.failures:
            broken += 1
            print(
                f"  - {failure.failure_type.value} (seq={failure.seq_no}): {failure.detail}",
                file=sys.stderr,
            )

    if not results:
        print("[OK] No audit events present yet (0 broken chains).")
        return 0

    return 1 if broken else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify APMS per-account SHA-256 audit chains.")
    parser.add_argument("--account-key", help="Verify a single account_chain_key.")
    parser.add_argument(
        "--verify-all-accounts",
        action="store_true",
        help="Verify every account chain in audit_events.",
    )
    args = parser.parse_args()
    return asyncio.run(_cli_main(args.account_key, args.verify_all_accounts))


if __name__ == "__main__":
    raise SystemExit(main())
