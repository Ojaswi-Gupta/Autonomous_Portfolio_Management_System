# APMS Operations, Crash Recovery & Forensic Audit Runbook

## 1. One-Command Local Evaluation (`<= 3 Minutes`)

```bash
make run
```

This single command:
1. Starts `postgres:18-alpine` (`pgdata:/var/lib/postgresql`) and waits for TCP `pg_isready -h 127.0.0.1`.
2. Runs `uv run alembic upgrade head` (financial schema + deferred balance & append-only triggers).
3. Runs `uv run python -m apms.simulation.runner --accounts 50 --days 504 --mode deterministic` (50 heterogeneous accounts, 504 trading days, 30 active LangGraph cycles including 6 stress shocks and mid-horizon profile downgrades).
4. Verifies `compliance_breaches = 0`, `unbalanced_tx = 0`, and `50/50` intact SHA-256 audit chains via `uv run python -m apms.audit.verifier --verify-all-accounts`.

---

## 2. Crash Recovery, Idempotency & `SIGTERM` Draining

- **Cooperative Shutdown (`RunControl`):** `SIGINT` and `SIGTERM` trigger `run_control.request_drain()`, allowing active worker tasks to commit their current atomic PostgreSQL transaction (`orders`, `ledger_postings`, `audit_events`) cleanly before exiting.
- **Idempotent Replay Safety:** Every order carries a deterministic state-derived key (`order:{run_id}:{external_code}:{cycle_idx}:{asset_code}`). Both `orders` (`uq_orders_idempotency_key`) and `ledger_transactions` (`uq_ledger_tx_source_idempotency`) deduplicate replays on restart with zero double-fills.
- **LangGraph HITL Checkpointing:** Paused `hitl_approval` workflows persist state inside PostgreSQL 18 (`AsyncPostgresSaver` with `LANGGRAPH_STRICT_MSGPACK=true`) keyed by `sim:{run_id}:acct:{external_code}:cycle:{cycle_idx}`. Operators can resume pending threads after service restarts via `Command(resume=...)`.

---

## 3. Production Cloud Operations (Render Free + Neon Free PG18)

- **Migrations (`DIRECT_DATABASE_URL`):** Run `uv run alembic upgrade head` against Neon's direct (non-pooled) endpoint before deploying new schema changes.
- **Runtime (`DATABASE_URL`):** Point the FastAPI service at Neon's pooled PgBouncer URL. `apms.db.session` sets `prepare_threshold=None`, `autocommit=True`, and `row_factory=dict_row` automatically.
- **Memory Guard:** Keep `MAX_CONCURRENCY <= 8` on Render Free (`512 MB` RAM limit) and `LLM_MODE=deterministic` (or `hybrid` with Groq `8,000 TPM` budget respected via 12-call cap).

---

## 4. Forensic Audit Verification

Walk every account's SHA-256 hash chain and verify double-entry ledger parity:

```bash
uv run python -m apms.audit.verifier --verify-all-accounts
docker compose exec -T db psql -P pager=off -U apms -d apms -c "
  SELECT COUNT(*) AS unbalanced_tx FROM (
    SELECT transaction_id FROM ledger_postings
    GROUP BY transaction_id
    HAVING SUM(CASE WHEN side='DEBIT' THEN amount ELSE 0 END)
        <> SUM(CASE WHEN side='CREDIT' THEN amount ELSE 0 END)
  ) t;
"
```
