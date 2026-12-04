"""Integration tests verifying 3-layer append-only audit_events guards and tamper detection."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apms.audit import (
    TamperFailureType,
    append_audit_event,
    verify_account_chain,
    verify_all_accounts,
)


async def test_audit_triggers_reject_update_delete_truncate_and_apms_app(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Verify row UPDATE/DELETE triggers, TRUNCATE trigger, and apms_app revocations."""
    chain_key = f"AUDIT_GUARD_{uuid.uuid4().hex[:8]}"

    async with session_factory() as session:
        await append_audit_event(
            session,
            account_chain_key=chain_key,
            event_type="GENESIS",
            actor="pytest",
            payload={"amount": Decimal("50000.00")},
        )
        await append_audit_event(
            session,
            account_chain_key=chain_key,
            event_type="ORDER_CHECK",
            actor="pytest",
            payload={"asset": "GSEC", "verdict": "PASS"},
        )
        await session.commit()

    for sql in (
        f"UPDATE audit_events SET actor = 'attacker' WHERE account_chain_key = '{chain_key}'",
        f"DELETE FROM audit_events WHERE account_chain_key = '{chain_key}'",
        "TRUNCATE TABLE audit_events",
    ):
        async with session_factory() as session:
            with pytest.raises(Exception, match="append-only"):
                await session.execute(text(sql))
                await session.commit()

    async with session_factory() as session:
        with pytest.raises(Exception, match="permission denied"):
            await session.execute(text("SET LOCAL ROLE apms_app"))
            await session.execute(
                text(f"DELETE FROM audit_events WHERE account_chain_key = '{chain_key}'")
            )
            await session.commit()

    async with session_factory() as session:
        res = await verify_account_chain(session, chain_key)
        assert res.intact is True and res.event_count == 2


async def test_verifier_detects_all_three_superuser_tamper_modes(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Simulate transactional rogue-superuser tampering and confirm exact failure classification."""
    chain_key = f"TAMPER_{uuid.uuid4().hex[:8]}"

    async with session_factory() as session:
        for i in range(1, 4):
            await append_audit_event(
                session,
                account_chain_key=chain_key,
                event_type=f"EVENT_{i}",
                actor="pytest",
                payload={"step": i, "amount": Decimal("100.00")},
            )
        await session.commit()

    # 1. Altered payload (rolled back so shared DB remains intact)
    async with session_factory() as session:
        await session.execute(
            text("ALTER TABLE audit_events DISABLE TRIGGER trg_audit_events_no_row_mutate")
        )
        await session.execute(
            text(
                "UPDATE audit_events SET payload_json = :payload "
                "WHERE account_chain_key = :k AND seq_no = 2"
            ),
            {"payload": '{"tampered":true}', "k": chain_key},
        )
        res = await verify_account_chain(session, chain_key)
        assert not res.intact
        assert any(f.failure_type == TamperFailureType.ALTERED_PAYLOAD for f in res.failures)
        await session.rollback()

    # 2. Deleted middle event
    async with session_factory() as session:
        await session.execute(
            text("ALTER TABLE audit_events DISABLE TRIGGER trg_audit_events_no_row_mutate")
        )
        await session.execute(
            text("DELETE FROM audit_events WHERE account_chain_key = :k AND seq_no = 2"),
            {"k": chain_key},
        )
        res = await verify_account_chain(session, chain_key)
        assert not res.intact
        assert any(
            f.failure_type == TamperFailureType.DELETED_OR_REORDERED_EVENT for f in res.failures
        )
        await session.rollback()

    # 3. Broken genesis anchor
    async with session_factory() as session:
        await session.execute(
            text("ALTER TABLE audit_events DISABLE TRIGGER trg_audit_events_no_row_mutate")
        )
        await session.execute(
            text("DELETE FROM audit_events WHERE account_chain_key = :k AND seq_no = 1"),
            {"k": chain_key},
        )
        res = await verify_account_chain(session, chain_key)
        assert not res.intact
        assert any(
            f.failure_type == TamperFailureType.BROKEN_GENESIS_ANCHOR for f in res.failures
        )
        await session.rollback()

    async with session_factory() as session:
        all_chains = await verify_all_accounts(session)
        target = next(c for c in all_chains if c.account_chain_key == chain_key)
        assert target.intact is True and target.event_count == 3
