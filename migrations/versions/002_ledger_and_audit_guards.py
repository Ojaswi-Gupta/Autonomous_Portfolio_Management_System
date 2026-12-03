"""Install deferred double-entry balance constraint trigger and 3-layer audit_events guards.

Revision ID: 002_ledger_and_audit_guards
Revises: 001_core_financial_schema
Create Date: 2026-12-03
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "002_ledger_and_audit_guards"
down_revision: str | Sequence[str] | None = "001_core_financial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Double-entry deferred constraint trigger ensuring SUM(DEBIT) = SUM(CREDIT) at COMMIT
    op.execute(
        """
        CREATE OR REPLACE FUNCTION fn_assert_ledger_tx_balanced()
        RETURNS TRIGGER AS $$
        DECLARE
            v_tx_id BIGINT;
            v_tx_exists BOOLEAN;
            v_debit NUMERIC(20, 8);
            v_credit NUMERIC(20, 8);
            v_cnt INTEGER;
        BEGIN
            v_tx_id := COALESCE(NEW.transaction_id, OLD.transaction_id);
            SELECT EXISTS(SELECT 1 FROM ledger_transactions WHERE id = v_tx_id) INTO v_tx_exists;
            IF NOT v_tx_exists THEN
                RETURN NULL;
            END IF;

            SELECT
                COALESCE(SUM(CASE WHEN side = 'DEBIT' THEN amount ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN side = 'CREDIT' THEN amount ELSE 0 END), 0),
                COUNT(*)
            INTO v_debit, v_credit, v_cnt
            FROM ledger_postings
            WHERE transaction_id = v_tx_id;

            IF v_cnt < 2 OR v_debit <> v_credit THEN
                RAISE EXCEPTION
                    'Unbalanced ledger transaction %: debits=%, credits=%, legs=%',
                    v_tx_id, v_debit, v_credit, v_cnt;
            END IF;
            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_ledger_tx_balanced
        AFTER INSERT OR UPDATE OR DELETE ON ledger_postings
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW
        EXECUTE FUNCTION fn_assert_ledger_tx_balanced();
        """
    )

    # 2. Layer 1 & 2: Append-only triggers on audit_events (row UPDATE/DELETE + statement TRUNCATE)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION fn_forbid_audit_row_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION
                'audit_events is append-only: % on row id=% is forbidden',
                TG_OP, OLD.id;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    op.execute(
        """
        CREATE TRIGGER trg_audit_events_no_row_mutate
        BEFORE UPDATE OR DELETE ON audit_events
        FOR EACH ROW
        EXECUTE FUNCTION fn_forbid_audit_row_mutation();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION fn_forbid_audit_truncate()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'audit_events is append-only: TRUNCATE is forbidden';
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    op.execute(
        """
        CREATE TRIGGER trg_audit_events_no_truncate
        BEFORE TRUNCATE ON audit_events
        FOR EACH STATEMENT
        EXECUTE FUNCTION fn_forbid_audit_truncate();
        """
    )

    # 3. Layer 3: Restricted non-owner application role (REVOKE UPDATE, DELETE, TRUNCATE)
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'apms_app') THEN
                CREATE ROLE apms_app NOLOGIN;
            END IF;
        END $$;
        """
    )
    op.execute("GRANT USAGE ON SCHEMA public TO apms_app;")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO apms_app;")
    op.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO apms_app;")
    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON audit_events FROM apms_app;")


def downgrade() -> None:
    op.execute("REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM apms_app;")
    op.execute("REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM apms_app;")
    op.execute("REVOKE USAGE ON SCHEMA public FROM apms_app;")

    op.execute("DROP TRIGGER IF EXISTS trg_audit_events_no_truncate ON audit_events;")
    op.execute("DROP FUNCTION IF EXISTS fn_forbid_audit_truncate();")
    op.execute("DROP TRIGGER IF EXISTS trg_audit_events_no_row_mutate ON audit_events;")
    op.execute("DROP FUNCTION IF EXISTS fn_forbid_audit_row_mutation();")

    op.execute("DROP TRIGGER IF EXISTS trg_ledger_tx_balanced ON ledger_postings;")
    op.execute("DROP FUNCTION IF EXISTS fn_assert_ledger_tx_balanced();")
