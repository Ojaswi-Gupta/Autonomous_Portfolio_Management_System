"""Integration tests for 32-worker concurrency, zero deadlocks, idempotency, and triggers."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apms.db.ledger import (
    InsufficientFundsError,
    PostingSpec,
    UnbalancedTransactionError,
    post_balanced_transaction,
)
from apms.db.models import LedgerAccount


async def test_32_worker_opposing_transfers_zero_deadlocks_and_conservation(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Run 32 concurrent opposing transfers across shared accounts with 0 deadlocks."""
    prefix = uuid.uuid4().hex[:8]
    acct_ids: list[int] = []
    initial_bal = Decimal("100000.00000000")

    async with session_factory() as session:
        accounts = [
            LedgerAccount(
                account_code=f"CONC_{prefix}_{i}",
                account_type="CASH",
                balance=initial_bal,
                allow_overdraft=False,
            )
            for i in range(4)
        ]
        session.add_all(accounts)
        await session.commit()
        acct_ids = [a.id for a in accounts]

    async def worker(worker_idx: int) -> bool:
        src_id = acct_ids[worker_idx % len(acct_ids)]
        dst_id = acct_ids[(worker_idx + 1) % len(acct_ids)]
        # Alternate directions so opposite pairs lock the exact same 2 rows concurrently
        if worker_idx % 2 == 1:
            src_id, dst_id = dst_id, src_id
        amount = Decimal("25.00000000")
        async with session_factory() as session:
            res = await post_balanced_transaction(
                session,
                source="conc_test",
                idempotency_key=f"conc:{prefix}:{worker_idx}",
                description=f"Concurrent transfer {worker_idx}",
                postings=[
                    PostingSpec(src_id, "CREDIT", amount),
                    PostingSpec(dst_id, "DEBIT", amount),
                ],
            )
            await session.commit()
            return res.created

    outcomes = await asyncio.gather(*(worker(i) for i in range(32)))
    assert all(outcomes)

    async with session_factory() as session:
        rows = (
            await session.scalars(select(LedgerAccount).where(LedgerAccount.id.in_(acct_ids)))
        ).all()
        total_bal = sum((Decimal(r.balance) for r in rows), Decimal("0"))
        assert total_bal == initial_bal * len(acct_ids)


async def test_duplicate_idempotency_replay_settles_once(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Replaying identical idempotency_key across tasks never double-posts balances."""
    prefix = uuid.uuid4().hex[:8]
    async with session_factory() as session:
        a = LedgerAccount(
            account_code=f"IDEM_A_{prefix}",
            account_type="CASH",
            balance=Decimal("5000.00000000"),
            allow_overdraft=False,
        )
        b = LedgerAccount(
            account_code=f"IDEM_B_{prefix}",
            account_type="CASH",
            balance=Decimal("1000.00000000"),
            allow_overdraft=False,
        )
        session.add_all([a, b])
        await session.commit()
        a_id, b_id = a.id, b.id

    async def replay_tx() -> bool:
        async with session_factory() as session:
            res = await post_balanced_transaction(
                session,
                source="idem_test",
                idempotency_key=f"idem:{prefix}:single",
                description="Idempotent replay test",
                postings=[
                    PostingSpec(a_id, "CREDIT", Decimal("500.00000000")),
                    PostingSpec(b_id, "DEBIT", Decimal("500.00000000")),
                ],
            )
            await session.commit()
            return res.created

    first = await replay_tx()
    second, third = await asyncio.gather(replay_tx(), replay_tx())
    assert first is True
    assert second is False and third is False

    async with session_factory() as session:
        a_row = await session.get(LedgerAccount, a_id)
        b_row = await session.get(LedgerAccount, b_id)
        assert a_row is not None and b_row is not None
        assert a_row.balance == Decimal("4500.00000000")
        assert b_row.balance == Decimal("1500.00000000")


async def test_deferred_balance_trigger_and_overdraft_guards(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Verify Python overdraft guard, Python balance guard, and PG18 deferred SQL trigger."""
    prefix = uuid.uuid4().hex[:8]
    async with session_factory() as session:
        cash = LedgerAccount(
            account_code=f"GUARD_CASH_{prefix}",
            account_type="CASH",
            balance=Decimal("100.00000000"),
            allow_overdraft=False,
        )
        eq = LedgerAccount(
            account_code=f"GUARD_EQ_{prefix}",
            account_type="EQUITY",
            balance=Decimal("100.00000000"),
            allow_overdraft=True,
        )
        session.add_all([cash, eq])
        await session.commit()
        cash_id, eq_id = cash.id, eq.id

    async with session_factory() as session:
        with pytest.raises(UnbalancedTransactionError):
            await post_balanced_transaction(
                session,
                source="guard",
                idempotency_key=f"unbal:{prefix}",
                description="Unbalanced",
                postings=[
                    PostingSpec(cash_id, "CREDIT", Decimal("10")),
                    PostingSpec(eq_id, "DEBIT", Decimal("5")),
                ],
            )

    async with session_factory() as session:
        with pytest.raises(InsufficientFundsError):
            await post_balanced_transaction(
                session,
                source="guard",
                idempotency_key=f"overdraft:{prefix}",
                description="Overdraft",
                postings=[
                    PostingSpec(cash_id, "CREDIT", Decimal("500")),
                    PostingSpec(eq_id, "DEBIT", Decimal("500")),
                ],
            )

    # Raw SQL unbalanced posting rejected by deferred PG18 constraint trigger at COMMIT
    async with session_factory() as session:
        tx_res = await session.execute(
            text(
                "INSERT INTO ledger_transactions (source, idempotency_key, description) "
                "VALUES ('raw_sql', :k, 'raw') RETURNING id"
            ),
            {"k": f"raw_unbal:{prefix}"},
        )
        tx_id = int(tx_res.scalar_one())
        await session.execute(
            text(
                "INSERT INTO ledger_postings "
                "(transaction_id, ledger_account_id, side, amount, balance_after) "
                "VALUES (:tx, :acct, 'DEBIT', 50.0, 150.0)"
            ),
            {"tx": tx_id, "acct": cash_id},
        )
        with pytest.raises(Exception, match="Unbalanced ledger transaction"):
            await session.commit()
