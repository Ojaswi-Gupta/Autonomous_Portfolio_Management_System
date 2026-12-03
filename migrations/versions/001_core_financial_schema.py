"""Create core PostgreSQL 18 financial, portfolio, ledger, and audit tables.

Revision ID: 001_core_financial_schema
Revises:
Create Date: 2026-12-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "001_core_financial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NUM_20_8 = sa.Numeric(20, 8)


def upgrade() -> None:
    op.create_table(
        "clients",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("external_code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("archetype", sa.String(length=64), nullable=False),
        sa.Column("aum_initial", NUM_20_8, nullable=False),
        sa.Column("consent_signed", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("consent_signed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "advisory_agreement_signed",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "restricted_tickers",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="ACTIVE"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("external_code", name="uq_clients_external_code"),
    )

    op.create_table(
        "risk_profiles",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("client_id", sa.BigInteger(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("risk_aversion", NUM_20_8, nullable=False),
        sa.Column("max_equity", NUM_20_8, nullable=False),
        sa.Column("min_cash", NUM_20_8, nullable=False),
        sa.Column("max_single", NUM_20_8, nullable=False),
        sa.Column("allow_hy", sa.Boolean(), nullable=False),
        sa.Column("esg_only", sa.Boolean(), nullable=False),
        sa.Column("max_fi_duration", NUM_20_8, nullable=False),
        sa.Column("max_drawdown", NUM_20_8, nullable=False),
        sa.Column("assessed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("client_id", "version", name="uq_risk_profiles_client_version"),
    )
    op.create_index(
        "ix_risk_profiles_client_active", "risk_profiles", ["client_id", "is_active"]
    )

    op.create_table(
        "portfolios",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("client_id", sa.BigInteger(), nullable=False),
        sa.Column("cash_ledger_account_id", sa.BigInteger(), nullable=True),
        sa.Column("nav", NUM_20_8, nullable=False),
        sa.Column("peak_nav", NUM_20_8, nullable=False),
        sa.Column("current_drawdown", NUM_20_8, nullable=False, server_default="0"),
        sa.Column("annualized_turnover", NUM_20_8, nullable=False, server_default="0"),
        sa.Column("cumulative_cost_ratio", NUM_20_8, nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="ACTIVE"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("client_id", name="uq_portfolios_client_id"),
    )

    op.create_table(
        "holdings",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("portfolio_id", sa.BigInteger(), nullable=False),
        sa.Column("asset_code", sa.String(length=32), nullable=False),
        sa.Column("quantity", NUM_20_8, nullable=False, server_default="0"),
        sa.Column("avg_cost_basis", NUM_20_8, nullable=False, server_default="0"),
        sa.Column("market_price", NUM_20_8, nullable=False, server_default="0"),
        sa.Column("market_value", NUM_20_8, nullable=False, server_default="0"),
        sa.Column("current_weight", NUM_20_8, nullable=False, server_default="0"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("quantity >= 0", name="ck_holdings_non_negative_qty"),
        sa.ForeignKeyConstraint(["portfolio_id"], ["portfolios.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("portfolio_id", "asset_code", name="uq_holdings_portfolio_asset"),
    )

    op.create_table(
        "market_prices",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("trading_day", sa.Integer(), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("asset_code", sa.String(length=32), nullable=False),
        sa.Column("close_price", NUM_20_8, nullable=False),
        sa.Column("daily_return", NUM_20_8, nullable=False, server_default="0"),
        sa.Column("regime_label", sa.String(length=32), nullable=False, server_default="NORMAL"),
        sa.Column("is_stale", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("source", sa.String(length=32), nullable=False, server_default="synthetic"),
        sa.CheckConstraint("close_price > 0", name="ck_market_prices_positive_close"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("trading_day", "asset_code", name="uq_market_prices_day_asset"),
    )
    op.create_index("ix_market_prices_asset_day", "market_prices", ["asset_code", "trading_day"])

    op.create_table(
        "rebalance_cycles",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("cycle_idx", sa.Integer(), nullable=False),
        sa.Column("trading_day", sa.Integer(), nullable=False),
        sa.Column("trigger_type", sa.String(length=32), nullable=False),
        sa.Column("macro_regime", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="RUNNING"),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "cycle_idx", name="uq_rebalance_cycles_run_cycle"),
    )

    op.create_table(
        "orders",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("cycle_id", sa.BigInteger(), nullable=False),
        sa.Column("portfolio_id", sa.BigInteger(), nullable=False),
        sa.Column("asset_code", sa.String(length=32), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("quantity", NUM_20_8, nullable=False),
        sa.Column("limit_price", NUM_20_8, nullable=False),
        sa.Column("filled_price", NUM_20_8, nullable=False),
        sa.Column("notional", NUM_20_8, nullable=False),
        sa.Column("slippage_fee", NUM_20_8, nullable=False, server_default="0"),
        sa.Column("brokerage_fee", NUM_20_8, nullable=False, server_default="0"),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("side IN ('BUY', 'SELL')", name="ck_orders_side"),
        sa.CheckConstraint("quantity > 0", name="ck_orders_positive_qty"),
        sa.ForeignKeyConstraint(["cycle_id"], ["rebalance_cycles.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["portfolio_id"], ["portfolios.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="uq_orders_idempotency_key"),
    )
    op.create_index("ix_orders_portfolio_cycle", "orders", ["portfolio_id", "cycle_id"])

    op.create_table(
        "ledger_accounts",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("portfolio_id", sa.BigInteger(), nullable=True),
        sa.Column("account_code", sa.String(length=96), nullable=False),
        sa.Column("account_type", sa.String(length=24), nullable=False),
        sa.Column("currency", sa.String(length=12), nullable=False, server_default="USD"),
        sa.Column("balance", NUM_20_8, nullable=False, server_default="0"),
        sa.Column(
            "allow_overdraft", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "account_type IN ('CASH', 'ASSET', 'CLEARING', 'FEE', 'EQUITY', 'LIABILITY')",
            name="ck_ledger_accounts_type",
        ),
        sa.ForeignKeyConstraint(["portfolio_id"], ["portfolios.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("account_code", name="uq_ledger_accounts_code"),
    )

    op.create_foreign_key(
        "fk_portfolios_cash_ledger_account",
        "portfolios",
        "ledger_accounts",
        ["cash_ledger_account_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "ledger_transactions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column(
            "posted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source", "idempotency_key", name="uq_ledger_tx_source_idempotency"),
    )

    op.create_table(
        "ledger_postings",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("transaction_id", sa.BigInteger(), nullable=False),
        sa.Column("ledger_account_id", sa.BigInteger(), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("amount", NUM_20_8, nullable=False),
        sa.Column("balance_after", NUM_20_8, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("side IN ('DEBIT', 'CREDIT')", name="ck_ledger_postings_side"),
        sa.CheckConstraint("amount > 0", name="ck_ledger_postings_positive_amount"),
        sa.ForeignKeyConstraint(["ledger_account_id"], ["ledger_accounts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["transaction_id"], ["ledger_transactions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ledger_postings_tx_id", "ledger_postings", ["transaction_id"])
    op.create_index("ix_ledger_postings_account_id", "ledger_postings", ["ledger_account_id"])

    op.create_table(
        "compliance_decisions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("cycle_id", sa.BigInteger(), nullable=True),
        sa.Column("portfolio_id", sa.BigInteger(), nullable=False),
        sa.Column("verdict", sa.String(length=24), nullable=False),
        sa.Column(
            "rule_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "measured",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "limits",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("policy_version", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "verdict IN ('PASS', 'REJECT', 'ESCALATE_HITL')", name="ck_compliance_verdict"
        ),
        sa.ForeignKeyConstraint(["cycle_id"], ["rebalance_cycles.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["portfolio_id"], ["portfolios.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_compliance_portfolio_created", "compliance_decisions", ["portfolio_id", "created_at"]
    )

    op.create_table(
        "audit_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("account_chain_key", sa.String(length=96), nullable=False),
        sa.Column("seq_no", sa.BigInteger(), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("actor", sa.String(length=64), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column("prev_hash", sa.String(length=64), nullable=False),
        sa.Column("event_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at_iso", sa.String(length=40), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("seq_no >= 1", name="ck_audit_seq_positive"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("account_chain_key", "seq_no", name="uq_audit_chain_seq"),
        sa.UniqueConstraint("account_chain_key", "event_hash", name="uq_audit_chain_hash"),
    )


def downgrade() -> None:
    op.drop_table("audit_events")
    op.drop_index("ix_compliance_portfolio_created", table_name="compliance_decisions")
    op.drop_table("compliance_decisions")
    op.drop_index("ix_ledger_postings_account_id", table_name="ledger_postings")
    op.drop_index("ix_ledger_postings_tx_id", table_name="ledger_postings")
    op.drop_table("ledger_postings")
    op.drop_table("ledger_transactions")
    op.drop_constraint("fk_portfolios_cash_ledger_account", "portfolios", type_="foreignkey")
    op.drop_table("ledger_accounts")
    op.drop_index("ix_orders_portfolio_cycle", table_name="orders")
    op.drop_table("orders")
    op.drop_table("rebalance_cycles")
    op.drop_index("ix_market_prices_asset_day", table_name="market_prices")
    op.drop_table("market_prices")
    op.drop_table("holdings")
    op.drop_table("portfolios")
    op.drop_index("ix_risk_profiles_client_active", table_name="risk_profiles")
    op.drop_table("risk_profiles")
    op.drop_table("clients")
