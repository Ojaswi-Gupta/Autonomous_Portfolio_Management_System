"""PostgreSQL 18 SQLAlchemy 2.1 ORM models using NUMERIC(20, 8) precision."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

NUM_20_8 = Numeric(20, 8)


class Base(DeclarativeBase):
    """Declarative base for all APMS financial and audit tables."""


class Client(Base):
    """Client account metadata, advisory consent, and account-level restrictions."""

    __tablename__ = "clients"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    external_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    archetype: Mapped[str] = mapped_column(String(64), nullable=False)
    aum_initial: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False)
    consent_signed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    consent_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    advisory_agreement_signed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    restricted_tickers: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    risk_profiles: Mapped[list[RiskProfile]] = relationship(back_populates="client")
    portfolio: Mapped[Portfolio | None] = relationship(back_populates="client", uselist=False)


class RiskProfile(Base):
    """Versioned client suitability constraints and SEBI renewal metadata."""

    __tablename__ = "risk_profiles"
    __table_args__ = (
        UniqueConstraint("client_id", "version", name="uq_risk_profiles_client_version"),
        Index("ix_risk_profiles_client_active", "client_id", "is_active"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    client_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    risk_aversion: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False)
    max_equity: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False)
    min_cash: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False)
    max_single: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False)
    allow_hy: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    esg_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    max_fi_duration: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False)
    max_drawdown: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False)
    assessed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    client: Mapped[Client] = relationship(back_populates="risk_profiles")


class Portfolio(Base):
    """Client portfolio valuation, drawdown watermark, and anti-churning telemetry."""

    __tablename__ = "portfolios"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    client_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("clients.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    cash_ledger_account_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "ledger_accounts.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_portfolios_cash_ledger_account",
        ),
        nullable=True,
    )
    nav: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False)
    peak_nav: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False)
    current_drawdown: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False, default=Decimal(0))
    annualized_turnover: Mapped[Decimal] = mapped_column(
        NUM_20_8, nullable=False, default=Decimal(0)
    )
    cumulative_cost_ratio: Mapped[Decimal] = mapped_column(
        NUM_20_8, nullable=False, default=Decimal(0)
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    client: Mapped[Client] = relationship(back_populates="portfolio")
    holdings: Mapped[list[Holding]] = relationship(back_populates="portfolio")


class Holding(Base):
    """Current asset position and weight within a client portfolio."""

    __tablename__ = "holdings"
    __table_args__ = (
        UniqueConstraint("portfolio_id", "asset_code", name="uq_holdings_portfolio_asset"),
        CheckConstraint("quantity >= 0", name="ck_holdings_non_negative_qty"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    portfolio_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("portfolios.id", ondelete="CASCADE"), nullable=False
    )
    asset_code: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False, default=Decimal(0))
    avg_cost_basis: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False, default=Decimal(0))
    market_price: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False, default=Decimal(0))
    market_value: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False, default=Decimal(0))
    current_weight: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False, default=Decimal(0))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    portfolio: Mapped[Portfolio] = relationship(back_populates="holdings")


class MarketPrice(Base):
    """Daily multi-asset price bar and regime metadata."""

    __tablename__ = "market_prices"
    __table_args__ = (
        UniqueConstraint("trading_day", "asset_code", name="uq_market_prices_day_asset"),
        CheckConstraint("close_price > 0", name="ck_market_prices_positive_close"),
        Index("ix_market_prices_asset_day", "asset_code", "trading_day"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    trading_day: Mapped[int] = mapped_column(Integer, nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    asset_code: Mapped[str] = mapped_column(String(32), nullable=False)
    close_price: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False)
    daily_return: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False, default=Decimal(0))
    regime_label: Mapped[str] = mapped_column(String(32), nullable=False, default="NORMAL")
    is_stale: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="synthetic")


class RebalanceCycle(Base):
    """Simulation or live rebalance cycle metadata and macro regime view."""

    __tablename__ = "rebalance_cycles"
    __table_args__ = (
        UniqueConstraint("run_id", "cycle_idx", name="uq_rebalance_cycles_run_cycle"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    cycle_idx: Mapped[int] = mapped_column(Integer, nullable=False)
    trading_day: Mapped[int] = mapped_column(Integer, nullable=False)
    trigger_type: Mapped[str] = mapped_column(String(32), nullable=False)
    macro_regime: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="RUNNING")
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Order(Base):
    """Executed or blocked portfolio rebalance order with deterministic idempotency key."""

    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint("side IN ('BUY', 'SELL')", name="ck_orders_side"),
        CheckConstraint("quantity > 0", name="ck_orders_positive_qty"),
        Index("ix_orders_portfolio_cycle", "portfolio_id", "cycle_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    cycle_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("rebalance_cycles.id", ondelete="CASCADE"), nullable=False
    )
    portfolio_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("portfolios.id", ondelete="CASCADE"), nullable=False
    )
    asset_code: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False)
    limit_price: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False)
    filled_price: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False)
    notional: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False)
    slippage_fee: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False, default=Decimal(0))
    brokerage_fee: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False, default=Decimal(0))
    idempotency_key: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class LedgerAccount(Base):
    """Double-entry ledger account (client cash, asset custody, fee, or clearing)."""

    __tablename__ = "ledger_accounts"
    __table_args__ = (
        CheckConstraint(
            "account_type IN ('CASH', 'ASSET', 'CLEARING', 'FEE', 'EQUITY', 'LIABILITY')",
            name="ck_ledger_accounts_type",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    portfolio_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("portfolios.id", ondelete="CASCADE"), nullable=True
    )
    account_code: Mapped[str] = mapped_column(String(96), unique=True, nullable=False)
    account_type: Mapped[str] = mapped_column(String(24), nullable=False)
    currency: Mapped[str] = mapped_column(String(12), nullable=False, default="USD")
    balance: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False, default=Decimal(0))
    allow_overdraft: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class LedgerTransaction(Base):
    """Idempotent double-entry transaction header."""

    __tablename__ = "ledger_transactions"
    __table_args__ = (
        UniqueConstraint("source", "idempotency_key", name="uq_ledger_tx_source_idempotency"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    posted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class LedgerPosting(Base):
    """Individual DEBIT or CREDIT leg belonging to a LedgerTransaction."""

    __tablename__ = "ledger_postings"
    __table_args__ = (
        CheckConstraint("side IN ('DEBIT', 'CREDIT')", name="ck_ledger_postings_side"),
        CheckConstraint("amount > 0", name="ck_ledger_postings_positive_amount"),
        Index("ix_ledger_postings_tx_id", "transaction_id"),
        Index("ix_ledger_postings_account_id", "ledger_account_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    transaction_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("ledger_transactions.id", ondelete="CASCADE"), nullable=False
    )
    ledger_account_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False
    )
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    amount: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False)
    balance_after: Mapped[Decimal] = mapped_column(NUM_20_8, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ComplianceDecision(Base):
    """Deterministic SEBI/FINRA pre-trade and post-trade compliance verdict record."""

    __tablename__ = "compliance_decisions"
    __table_args__ = (
        CheckConstraint(
            "verdict IN ('PASS', 'REJECT', 'ESCALATE_HITL')",
            name="ck_compliance_verdict",
        ),
        Index("ix_compliance_portfolio_created", "portfolio_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    cycle_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("rebalance_cycles.id", ondelete="SET NULL"), nullable=True
    )
    portfolio_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("portfolios.id", ondelete="CASCADE"), nullable=False
    )
    verdict: Mapped[str] = mapped_column(String(24), nullable=False)
    rule_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    measured: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    limits: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    policy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AuditEvent(Base):
    """Append-only, per-account SHA-256 hash-chained audit event log."""

    __tablename__ = "audit_events"
    __table_args__ = (
        UniqueConstraint("account_chain_key", "seq_no", name="uq_audit_chain_seq"),
        UniqueConstraint("account_chain_key", "event_hash", name="uq_audit_chain_hash"),
        CheckConstraint("seq_no >= 1", name="ck_audit_seq_positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    account_chain_key: Mapped[str] = mapped_column(String(96), nullable=False)
    seq_no: Mapped[int] = mapped_column(BigInteger, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    actor: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    event_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at_iso: Mapped[str] = mapped_column(String(40), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
