"""Per-account SHA-256 hash-chain verification endpoint."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apms.api.deps import DbSession
from apms.api.schemas import AuditEventItem, AuditFailureItem, AuditVerifyResponse
from apms.audit.verifier import verify_account_chain
from apms.db.models import AuditEvent, Client, Portfolio

router = APIRouter(prefix="/api/v1/audit", tags=["audit"])


async def _resolve_chain_key(session: AsyncSession, account_id: str) -> str:
    if account_id.isdigit():
        num_id = int(account_id)
        port = await session.get(Portfolio, num_id)
        if port is not None:
            client = await session.get(Client, port.client_id)
            if client is not None:
                return client.external_code
        client = await session.get(Client, num_id)
        if client is not None:
            return client.external_code
    return account_id


@router.get("/{account_id}/verify", response_model=AuditVerifyResponse)
async def verify_account_audit_chain(
    account_id: str,
    session: DbSession,
) -> AuditVerifyResponse:
    """Walk an account's SHA-256 hash chain and verify integrity."""
    chain_key = await _resolve_chain_key(session, account_id)
    res = await verify_account_chain(session, chain_key)
    if res.event_count == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No audit chain events found for account {account_id!r}.",
        )

    recent_rows = (
        await session.scalars(
            select(AuditEvent)
            .where(AuditEvent.account_chain_key == chain_key)
            .order_by(AuditEvent.seq_no.desc())
            .limit(15)
        )
    ).all()

    return AuditVerifyResponse(
        account_chain_key=res.account_chain_key,
        event_count=res.event_count,
        intact=res.intact,
        head_hash=res.head_hash,
        failures=[
            AuditFailureItem(
                seq_no=f.seq_no,
                failure_type=f.failure_type.value,
                detail=f.detail,
            )
            for f in res.failures
        ],
        recent_events=[
            AuditEventItem(
                seq_no=e.seq_no,
                event_type=e.event_type,
                actor=e.actor,
                created_at_iso=e.created_at_iso,
                payload_sha256=e.payload_sha256,
                prev_hash=e.prev_hash,
                event_hash=e.event_hash,
                payload_json=e.payload_json,
            )
            for e in recent_rows
        ],
    )
