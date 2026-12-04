# APMS Architecture & Financial Persistence Specification

## 1. Control-Plane / Deterministic-Execution Split

APMS separates probabilistic reasoning from deterministic financial execution:

- **Control Plane (LangGraph 1.2 + Checkpointer):** Orchestrates macro-regime views, drift checks, human-in-the-loop (HITL) `interrupt()` escalations, retries, timeouts, and durable execution state. LLMs **never** mutate account balances, compute share quantities, or override compliance ceilings.
- **Deterministic Execution Plane (SciPy SLSQP + Compliance Gate + PostgreSQL 18):** Computes optimal allocations, sizes exact `Decimal` (`ROUND_HALF_EVEN`) orders, enforces SEBI IA + FINRA Rule 2111 constraints, settles balanced double-entry postings, and appends per-account SHA-256 hash-chained audit events.

---

## 2. PostgreSQL 18 Core Schema (`NUMERIC(20, 8)`)

All monetary balances, quantities, fill prices, slippage/brokerage fees, and portfolio weights are stored as `NUMERIC(20, 8)` in PostgreSQL 18 (migrated via [`001_core_financial_schema.py`](migrations/versions/001_core_financial_schema.py)):

| Table | Purpose | Key Invariants |
|---|---|---|
| `clients` | Client metadata, advisory agreement & consent flags, restricted tickers | Unique `external_code` |
| `risk_profiles` | Versioned suitability limits (`max_equity`, `min_cash`, `max_single`, `allow_hy`, `esg_only`, `max_fi_duration`, `max_drawdown`) | Unique `(client_id, version)`, 365-day renewal tracking |
| `portfolios` | NAV, peak NAV watermark, drawdown, turnover, cost ratio | 1:1 with `clients`, linked to cash ledger account |
| `holdings` | Per-asset position quantity, cost basis, market value, weight | `quantity >= 0`, unique `(portfolio_id, asset_code)` |
| `market_prices` | Multi-asset daily close prices, returns, regime labels, stale flags | `close_price > 0`, unique `(trading_day, asset_code)` |
| `rebalance_cycles` | Simulation/rebalance batch metadata & macro regime | Unique `(run_id, cycle_idx)` |
| `orders` | Individual BUY/SELL orders with slippage & brokerage fees | `quantity > 0`, unique `idempotency_key` |
| `ledger_accounts` | Double-entry accounts (`CASH`, `ASSET`, `CLEARING`, `FEE`, `EQUITY`, `LIABILITY`) | `allow_overdraft` guard, unique `account_code` |
| `ledger_transactions` | Idempotent transaction header | `UNIQUE (source, idempotency_key)` |
| `ledger_postings` | Individual `DEBIT`/`CREDIT` legs with running `balance_after` | `amount > 0`, deferred balance trigger |
| `compliance_decisions` | Pre-trade and post-trade `PASS`/`REJECT`/`ESCALATE_HITL` records | Policy version + measured vs. limit JSONB |
| `audit_events` | Canonical UTF-8 JSON (`TEXT`) + SHA-256 hash chain per account | 3-layer append-only guards, unique `(account_chain_key, seq_no)` |

---

## 3. Double-Entry Ledger & Deadlock-Free Concurrency

1. **Idempotent Replay Safety:** `ledger_transactions` enforces `UNIQUE (source, idempotency_key)`. `post_balanced_transaction` uses `INSERT ... ON CONFLICT DO NOTHING RETURNING id` so duplicate retries return the existing transaction without double-posting.
2. **Deadlock-Free Locking Order:** Before mutating balances, `ledger.py` sorts all touched `ledger_account_id` values in **strictly ascending order** and locks rows via `SELECT ... FROM ledger_accounts WHERE id = ANY(:ids) ORDER BY id ASC FOR UPDATE`. Consistent global lock ordering eliminates cyclic AB-BA deadlocks across concurrent workers.
3. **Database-Enforced Parity:** Migration [`002_ledger_and_audit_guards.py`](migrations/versions/002_ledger_and_audit_guards.py) installs `CONSTRAINT TRIGGER trg_ledger_tx_balanced` (`DEFERRABLE INITIALLY DEFERRED`), verifying at `COMMIT` time that every transaction has `COUNT(*) >= 2` postings and `SUM(DEBIT) = SUM(CREDIT)`.

---

## 4. Three-Layer Append-Only Audit Log & Hash Chain

`audit_events` implements defense-in-depth immutability and tamper detection:

1. **Row-Level Mutation Guard:** `trg_audit_events_no_row_mutate` (`BEFORE UPDATE OR DELETE FOR EACH ROW`) rejects any update or deletion of historical audit rows.
2. **Statement-Level Truncation Guard:** `trg_audit_events_no_truncate` (`BEFORE TRUNCATE FOR EACH STATEMENT`) closes the PostgreSQL gap where row triggers do not fire on `TRUNCATE`.
3. **Least-Privilege DB Role:** Non-owner role `apms_app` receives `SELECT, INSERT` only on `audit_events` (`REVOKE UPDATE, DELETE, TRUNCATE ON audit_events FROM apms_app`).

### Per-Account SHA-256 Hash Chain
- Writers acquire `SELECT pg_advisory_xact_lock(hashtext(account_chain_key))` before reading the chain head (`seq_no`, `event_hash`), guaranteeing strict linear sequencing without lock contention across distinct client accounts.
- Payloads are serialized as canonical UTF-8 JSON in `TEXT` (sorted keys, UTC ISO-8601 millisecond timestamps, normalized `Decimal` strings) rather than `JSONB`, preventing PostgreSQL whitespace/key/number reformatting from breaking hashes.
- `apms.audit.verifier` classifies three integrity failures:
  - `ALTERED_PAYLOAD`
  - `DELETED_OR_REORDERED_EVENT`
  - `BROKEN_GENESIS_ANCHOR`

### Honest Threat Model
APMS describes `audit_events` as **append-only and tamper-evident** (not "tamper-proof"). Database triggers and role revocations block standard application compromise, but a rogue PostgreSQL superuser who disables triggers and rewrites the chain tail can only be defeated by anchoring periodic chain-head digests externally (e.g., WORM S3 Object Lock or signed release manifests).

---

## 5. LangGraph Checkpointer & Neon PgBouncer Compatibility

- `LANGGRAPH_STRICT_MSGPACK=true` is enforced at startup (`apms.config.Settings` and `apms.db.session.init_checkpointer`).
- `psycopg_pool.AsyncConnectionPool` configures `autocommit=True`, `row_factory=dict_row`, and `prepare_threshold=None` so `AsyncPostgresSaver(pool)` operates reliably behind Neon's transaction-mode PgBouncer without prepared-statement collisions.
- Alembic migrations read `DIRECT_DATABASE_URL` (non-pooled direct endpoint) while runtime queries and checkpointer pools use `DATABASE_URL`.

---

## 6. 12-Asset Market Engine, Shrinkage Estimator & Stress Scenarios

- **12-Asset Universe (`src/apms/market/universe.py`):** Spans Sovereign G-Sec (`GSEC`), Investment-Grade Credit (`AAA_BOND`, `AA_BOND`), High-Yield (`HY_CREDIT`), Equities (`LARGE_CAP`, `MID_CAP`, `INTL_EQ`, `ESG_EQ`), Alternatives (`GOLD`, `REIT_INVIT`), Cash (`TBILL_CASH`), and Green Bonds (`GREEN_BOND`), with explicit duration, ESG eligibility, and per-asset slippage/brokerage bps.
- **Deterministic & Out-of-Sample Feeds:** `generate_synthetic_market` drives a fixed-seed regime-switching Cholesky-correlated GBM (`504` days x `12` assets = `6,048` bars). `load_prices_from_csv` ingests unseen evaluation CSVs, and `fetch_market_prices_with_fallback` caches `yfinance` bars locally while falling back silently to synthetic generation on `YFRateLimitError` (HTTP 429) or offline environments.
- **Adversarial Guards & 6 Stress Scenarios (`src/apms/market/scenarios.py`):** `sanitize_market_prices` repairs `NaN`/`inf`/non-positive or missing observations and marks repaired rows `is_stale=True`. Six shock injectors (`LIQUIDITY_CRASH`, `RATE_HIKE_DURATION_SELLOFF`, `CREDIT_SPREAD_BLOWOUT`, `STAGFLATION_SPIKE`, `EQUITY_CONCENTRATION_MELT_UP`, `FLASH_CRASH`) test drawdown and concentration controls.
- **Ledoit-Wolf Shrinkage (`src/apms/market/analytics.py`):** Analytical diagonal shrinkage guarantees symmetric positive-definite (SPD) covariance matrices even when rolling sample windows are shorter than the 12-asset dimension.

---

## 7. Analytical-Jacobian SLSQP & LangGraph 1.2 Orchestration

### Analytical-Jacobian Mean-Variance Formulation
`src/apms/optimizer/slsqp.py` minimizes:
`0.5 * risk_aversion * (w^T @ cov @ w) - (mu^T @ w)`
subject to `sum(w) = 1.0`, `eq_mask @ w <= max_equity`, `durations @ w <= max_fi_duration`, and per-asset bounds `[lo_i, hi_i]`, supplying precomputed analytical Jacobians for both the objective (`jac=True`) and every linear constraint with warm starts (`ftol=1e-7`, `maxiter=60`) and deterministic Cash+FI fallback.

### LangGraph 1.2 Async State Machine

```mermaid
flowchart TD
    START([START]) --> macro_regime["macro_regime (Deterministic / Groq-Gemini Hybrid)"]
    macro_regime --> drift_monitor["drift_monitor (SEBI, Stale Price & Drawdown Check)"]
    drift_monitor -->|SEBI Invalid| safe_fallback["safe_fallback (Defensive Hold)"]
    drift_monitor -->|Valid| optimizer["optimizer (SLSQP + Decimal Order Sizer)"]
    optimizer --> compliance_gate["compliance_gate (SEBI IA + FINRA Rule 2111)"]
    compliance_gate -->|PASS| execution["execution (Idempotent Double-Entry Settlement)"]
    compliance_gate -->|ESCALATE_HITL| hitl_approval["hitl_approval (LangGraph interrupt)"]
    compliance_gate -->|REJECT, retries < 2| remediation["remediation (Safe De-Risk Vector)"]
    compliance_gate -->|REJECT, capped| safe_fallback
    remediation --> compliance_gate
    hitl_approval -->|Approved| execution
    hitl_approval -->|Rejected| safe_fallback
    execution --> audit_summary["audit_summary (SHA-256 Chain Telemetry)"]
    safe_fallback --> audit_summary
    audit_summary --> END([END])
```

---

## 8. Empirical 1x & 10x Scaling Profile & Bottleneck Analysis

Measured against isolated `postgres:18-alpine` containers (`benchmarks/results.json`):

| Scale | Accounts | Trading Days | Cycles | SLSQP Solves/s | Median SLSQP | End-to-End Time | Orders Settled | Breaches / Unbalanced / Broken |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **1x** | `50` | `504` | `30` | `1,888.7` | `0.507 ms` | `33.291 s` | `9,314` | `0 / 0 / 0` |
| **10x** | `500` | `504` | `30` | `2,086.4` | `0.461 ms` | `358.137 s` | `92,896` | `0 / 0 / 0` |

- **Container Memory Footprint (`apms:dev`):** `248.46 MB` `VmRSS` (`183.4 MiB` Docker working set after `/ready` + `/api/v1/portfolios` warm-up), leaving > 260 MB headroom under Render Free's `512 MB` RAM limit.

### Exact 10x Bottlenecks & Remediation
1. **Per-Order Ledger Round-Trips:** Settling `92,896` orders individually issues one `post_balanced_transaction` + `Order` upsert per order (~95% of 10x wall time). **Remediation:** Batch all orders of an account's cycle into a single multi-leg `ledger_transaction` and use `executemany`/COPY for `orders` & `holdings` (~4–6x DB speedup).
2. **Per-Account `AsyncPostgresSaver` Serialization:** Each cycle performs 500 checkpoint writes (`~11.6 s/cycle` at concurrency `16`). **Remediation:** Shard accounts across N horizontal worker processes (`APMS_WORKER_ID`) and keep `durability="exit"` for batch sweeps.
3. **Hot System Row Avoidance:** Using per-account `FEE:{external_code}` ledger accounts eliminates cross-account lock serialization during concurrent settlement.
