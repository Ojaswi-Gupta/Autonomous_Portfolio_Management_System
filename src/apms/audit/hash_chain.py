"""Per-account SHA-256 hash-chained audit log writer using pg_advisory_xact_lock."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apms.db.models import AuditEvent

GENESIS_PREV_HASH = "0" * 64
QUANT_8 = Decimal("0.00000001")


def _format_utc_ms(dt: datetime) -> str:
    utc_dt = dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    ms = utc_dt.microsecond // 1000
    return f"{utc_dt.strftime('%Y-%m-%dT%H:%M:%S')}.{ms:03d}Z"


def _normalize_for_json(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value.quantize(QUANT_8, rounding=ROUND_HALF_EVEN), "f")
    if isinstance(value, datetime):
        return _format_utc_ms(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {
            str(k): _normalize_for_json(v)
            for k, v in sorted(value.items(), key=lambda x: str(x[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_normalize_for_json(item) for item in value]
    return value


def canonical_json(payload: dict[str, Any]) -> str:
    """Serialize payload into deterministic canonical UTF-8 JSON."""
    normalized = _normalize_for_json(payload)
    return json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_payload_sha256(payload_json: str) -> str:
    """Compute SHA-256 hex digest of canonical UTF-8 JSON payload."""
    return hashlib.sha256(payload_json.encode("utf-8")).hexdigest()


def compute_event_hash(
    *,
    account_chain_key: str,
    seq_no: int,
    created_at_iso: str,
    event_type: str,
    actor: str,
    prev_hash: str,
    payload_sha256: str,
) -> str:
    """Compute chained SHA-256 digest linking previous event hash and payload digest."""
    envelope = (
        f"{account_chain_key}|{seq_no}|{created_at_iso}|"
        f"{event_type}|{actor}|{prev_hash}|{payload_sha256}"
    )
    return hashlib.sha256(envelope.encode("utf-8")).hexdigest()


async def append_audit_event(
    session: AsyncSession,
    *,
    account_chain_key: str,
    event_type: str,
    actor: str,
    payload: dict[str, Any],
    created_at: datetime | None = None,
) -> AuditEvent:
    """Append a tamper-evident audit event under a per-account advisory transaction lock."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:chain_key))"),
        {"chain_key": account_chain_key},
    )

    head_res = await session.execute(
        text(
            """
            SELECT seq_no, event_hash
            FROM audit_events
            WHERE account_chain_key = :chain_key
            ORDER BY seq_no DESC
            LIMIT 1
            """
        ),
        {"chain_key": account_chain_key},
    )
    head = head_res.mappings().first()
    if head is None:
        seq_no = 1
        prev_hash = GENESIS_PREV_HASH
    else:
        seq_no = int(head["seq_no"]) + 1
        prev_hash = str(head["event_hash"])

    now_dt = created_at or datetime.now(UTC)
    created_at_iso = _format_utc_ms(now_dt)
    payload_json = canonical_json(payload)
    payload_sha256 = compute_payload_sha256(payload_json)
    event_hash = compute_event_hash(
        account_chain_key=account_chain_key,
        seq_no=seq_no,
        created_at_iso=created_at_iso,
        event_type=event_type,
        actor=actor,
        prev_hash=prev_hash,
        payload_sha256=payload_sha256,
    )

    event = AuditEvent(
        account_chain_key=account_chain_key,
        seq_no=seq_no,
        event_type=event_type,
        actor=actor,
        payload_json=payload_json,
        payload_sha256=payload_sha256,
        prev_hash=prev_hash,
        event_hash=event_hash,
        created_at_iso=created_at_iso,
    )
    session.add(event)
    await session.flush()
    return event
