"""Deadlock-free Decimal double-entry ledger engine backed by PostgreSQL 18."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Literal

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from apms.db.models import LedgerAccount, LedgerPosting

QUANT_8 = Decimal("0.00000001")
DEBIT_NORMAL_TYPES = frozenset({"CASH", "ASSET", "FEE"})
CREDIT_NORMAL_TYPES = frozenset({"EQUITY", "LIABILITY", "CLEARING"})


class LedgerError(Exception):
    """Base exception for double-entry ledger violations."""


class UnbalancedTransactionError(LedgerError):
    """Raised when debits and credits do not match to 8 decimal places."""


class InsufficientFundsError(LedgerError):
    """Raised when a posting violates non-overdraft balance rules."""


class AccountNotFoundError(LedgerError):
    """Raised when one or more referenced ledger accounts do not exist."""


@dataclass(frozen=True, slots=True)
class PostingSpec:
    """Single debit or credit leg of a balanced double-entry transaction."""

    ledger_account_id: int
    side: Literal["DEBIT", "CREDIT"]
    amount: Decimal


@dataclass(frozen=True, slots=True)
class LedgerTransactionResult:
    """Outcome of posting (or idempotently replaying) a ledger transaction."""

    transaction_id: int
    created: bool
    posting_count: int
    total_amount: Decimal


def quantize_decimal(value: Decimal | int | float | str) -> Decimal:
    """Quantize a numeric value to NUMERIC(20, 8) using ROUND_HALF_EVEN."""
    dec = value if isinstance(value, Decimal) else Decimal(str(value))
    return dec.quantize(QUANT_8, rounding=ROUND_HALF_EVEN)


def _apply_balance_delta(
    account_type: str, balance: Decimal, side: str, amount: Decimal
) -> Decimal:
    if account_type in DEBIT_NORMAL_TYPES:
        delta = amount if side == "DEBIT" else -amount
    elif account_type in CREDIT_NORMAL_TYPES:
        delta = amount if side == "CREDIT" else -amount
    else:
        raise LedgerError(f"Unsupported ledger account_type: {account_type!r}")
    return quantize_decimal(balance + delta)


async def post_balanced_transaction(
    session: AsyncSession,
    *,
    source: str,
    idempotency_key: str,
    description: str,
    postings: Sequence[PostingSpec],
) -> LedgerTransactionResult:
    """Atomically post an idempotent, deadlock-free double-entry transaction.

    Touched ledger_accounts are locked via ``SELECT ... FOR UPDATE`` in strictly
    ascending ``id`` order before updating balances or inserting postings.
    """
    if len(postings) < 2:
        raise UnbalancedTransactionError("A double-entry transaction requires at least 2 postings.")

    normalized: list[PostingSpec] = []
    total_debits = Decimal("0.00000000")
    total_credits = Decimal("0.00000000")

    for leg in postings:
        amt = quantize_decimal(leg.amount)
        if amt <= Decimal("0"):
            raise UnbalancedTransactionError(f"Posting amount must be positive, got {amt}.")
        if leg.side == "DEBIT":
            total_debits = quantize_decimal(total_debits + amt)
        elif leg.side == "CREDIT":
            total_credits = quantize_decimal(total_credits + amt)
        else:
            raise LedgerError(f"Invalid posting side: {leg.side!r}")
        normalized.append(PostingSpec(leg.ledger_account_id, leg.side, amt))

    if total_debits != total_credits:
        raise UnbalancedTransactionError(
            f"Unbalanced transaction: debits={total_debits}, credits={total_credits}"
        )

    insert_res = await session.execute(
        text(
            """
            INSERT INTO ledger_transactions (source, idempotency_key, description)
            VALUES (:source, :idempotency_key, :description)
            ON CONFLICT (source, idempotency_key) DO NOTHING
            RETURNING id
            """
        ),
        {
            "source": source,
            "idempotency_key": idempotency_key,
            "description": description,
        },
    )
    tx_id = insert_res.scalar_one_or_none()
    if tx_id is None:
        existing_res = await session.execute(
            text(
                """
                SELECT id FROM ledger_transactions
                WHERE source = :source AND idempotency_key = :idempotency_key
                """
            ),
            {"source": source, "idempotency_key": idempotency_key},
        )
        existing_id = int(existing_res.scalar_one())
        return LedgerTransactionResult(
            transaction_id=existing_id,
            created=False,
            posting_count=0,
            total_amount=total_debits,
        )

    sorted_account_ids = sorted({leg.ledger_account_id for leg in normalized})
    acct_stmt = (
        select(LedgerAccount)
        .where(LedgerAccount.id.in_(sorted_account_ids))
        .order_by(LedgerAccount.id.asc())
        .with_for_update()
    )
    locked_accounts = {acct.id: acct for acct in (await session.scalars(acct_stmt)).all()}
    missing = set(sorted_account_ids) - set(locked_accounts.keys())
    if missing:
        raise AccountNotFoundError(f"Missing ledger account IDs: {sorted(missing)}")

    new_postings: list[LedgerPosting] = []
    for leg in normalized:
        acct = locked_accounts[leg.ledger_account_id]
        next_balance = _apply_balance_delta(
            acct.account_type,
            quantize_decimal(acct.balance),
            leg.side,
            leg.amount,
        )
        if next_balance < Decimal("0") and not acct.allow_overdraft:
            raise InsufficientFundsError(
                f"Account {acct.account_code} (id={acct.id}) would become negative: {next_balance}"
            )
        acct.balance = next_balance
        new_postings.append(
            LedgerPosting(
                transaction_id=int(tx_id),
                ledger_account_id=acct.id,
                side=leg.side,
                amount=leg.amount,
                balance_after=next_balance,
            )
        )

    session.add_all(new_postings)
    await session.flush()

    return LedgerTransactionResult(
        transaction_id=int(tx_id),
        created=True,
        posting_count=len(new_postings),
        total_amount=total_debits,
    )
