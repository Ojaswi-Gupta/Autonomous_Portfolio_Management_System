# APMS Operations, Crash Recovery & Cloud Deployment Runbook

## 1. One-Command Local Evaluation (`<= 3 Minutes`)

```bash
make run
```
or fully containerized:
```bash
docker compose up --build --abort-on-container-exit
```

Both commands:
1. Start `postgres:18-alpine` (`pgdata:/var/lib/postgresql`) and wait for TCP `pg_isready -h 127.0.0.1`.
2. Run `alembic upgrade head` (12 core `NUMERIC(20, 8)` tables, deferred balance trigger, 3-layer append-only `audit_events` guards).
3. Run `python -m apms.simulation.runner --accounts 50 --days 504 --mode deterministic` (`30` active LangGraph cycles including `6` stress shocks and mid-horizon profile downgrades).
4. Verify `compliance_breaches = 0`, `unbalanced_tx = 0`, and `50/50` intact SHA-256 audit chains via `python -m apms.audit.verifier --verify-all-accounts`.

---

## 2. Crash Recovery, Idempotency & `SIGTERM` Draining

- **PID 1 Signal Handling:** `Dockerfile` uses `exec uvicorn ...` so `SIGTERM` reaches FastAPI `lifespan` and `RunControl.request_drain()` directly without being swallowed by `/bin/sh`.
- **Cooperative Drain:** `SIGINT` and `SIGTERM` trigger `run_control.request_drain()`, allowing in-flight worker tasks to commit their current atomic PostgreSQL transaction before exiting cleanly.
- **Idempotent Replay Safety:** Every order carries a deterministic state-derived key (`order:{run_id}:{external_code}:{cycle_idx}:{asset_code}`). Both `orders` (`uq_orders_idempotency_key`) and `ledger_transactions` (`uq_ledger_tx_source_idempotency`) deduplicate replays on restart with zero double-fills.
- **LangGraph HITL Checkpointing:** Paused `hitl_approval` workflows persist state inside PostgreSQL 18 (`AsyncPostgresSaver` with `LANGGRAPH_STRICT_MSGPACK=true`) keyed by `sim:{run_id}:acct:{external_code}:cycle:{cycle_idx}`. Operators can resume pending threads after service restarts via `POST /api/v1/approvals/{thread_id}/resume`.

---

## 3. Production Cloud Deployment (`Render Free` + `Neon Free PG18`)

1. **Provision Neon Free Serverless PostgreSQL 18:**
   - Copy the **direct** connection string (`postgresql+psycopg://...` without `-pooler`) -> set as `DIRECT_DATABASE_URL`.
   - Copy the **pooled PgBouncer** connection string (`-pooler` hostname) -> set as `DATABASE_URL`.
   - `apms.db.session` automatically configures `autocommit=True`, `row_factory=dict_row`, and `prepare_threshold=None` for PgBouncer transaction pooling compatibility.
2. **Deploy Render Blueprint (`render.yaml`):**
   - Connect the GitHub repository in Render Blueprints; Render reads `render.yaml` (`plan: free`, `dockerfilePath: ./Dockerfile`, `healthCheckPath: /health`, `preDeployCommand: alembic upgrade head`).
   - Supply `DATABASE_URL`, `DIRECT_DATABASE_URL`, and optional `GROQ_API_KEY` / `GOOGLE_API_KEY` (leave `LLM_MODE=deterministic` for zero-key offline operation).
   - Verify live deployment via `curl /health` and `curl /ready`, confirming memory stays inside `512 MB` (`248.46 MB` measured RSS at `MAX_CONCURRENCY=4`).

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
