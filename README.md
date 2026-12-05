# Autonomous Portfolio Management System (APMS)

**Yubi Engineering Campus Challenge — Problem Statement 5**

APMS is an autonomous multi-agent portfolio management system engineered to manage **50 heterogeneous client accounts** continuously across **504 trading days (2 years)** with **0 compliance breaches**, **0 unbalanced double-entry Decimal transactions**, and **100% intact per-account SHA-256 hash-chained audit logs** backed by **PostgreSQL 18**.

---

## Core Architecture (Control-Plane / Deterministic-Execution Split)

```text
Market Data (12-Asset Universe + 6 Stress Shocks + CSV / Cached yfinance Fallback)
   │
   ▼
LangGraph 1.2 Control Plane (AsyncPostgresSaver + LANGGRAPH_STRICT_MSGPACK=true)
   ├── macro_regime_node   ─▶ Deterministic scorer (0 API calls) | Hybrid Groq/Gemini (<=12 calls)
   ├── drift_monitor_node  ─▶ SEBI consent/365d expiry, stale price & drawdown checks
   ├── optimizer_node      ─▶ Analytical-Jacobian SciPy SLSQP + Decimal ROUND_HALF_EVEN sizer
   ├── compliance_gate     ─▶ Non-bypassable SEBI IA + FINRA Rule 2111 / Reg BI gate
   │     ├── REJECT        ─▶ remediation_node (capped) -> safe_fallback_node
   │     └── ESCALATE_HITL ─▶ hitl_approval_node (interrupt() -> Command(resume=...))
   ├── execution_node      ─▶ Sorted SELECT ... FOR UPDATE + double-entry ledger + idempotency key
   └── audit_summary_node  ─▶ pg_advisory_xact_lock + canonical UTF-8 JSON SHA-256 chain
```

---

## One-Command Evaluation Routines (`< 1 Minute`)

### Option A: Local `make run` (Host Python `uv` + PG18 Container)
```bash
make run
```
Starts `postgres:18-alpine`, applies Alembic migrations (`001` + `002` triggers), seeds 12-asset x 504-day market data and 50 heterogeneous accounts across 5 archetypes, runs the full 30-cycle / 504-day multi-agent simulation in deterministic offline mode, verifies `0` compliance breaches and `0` unbalanced transactions, and walks all `50/50` SHA-256 audit chains.

### Option B: Full Containerized Stack (`docker compose`)
```bash
docker compose up --build --abort-on-container-exit
```
Builds the pinned non-root runtime image (`ghcr.io/astral-sh/uv:0.13.12` + `python:3.12.13-slim-trixie`), starts `postgres:18-alpine` (mounted at `/var/lib/postgresql`), executes migrations + full 50-account x 504-day simulation + audit chain verification inside the `eval` container, prints summary metrics, and exits cleanly (`0`).

### Testing, Linting, Real Datasets & Verification
```bash
make test       # Pytest + Hypothesis + Testcontainers (postgres:18-alpine)
make lint       # Ruff lint across src/, tests/, migrations/, scripts/, benchmarks/
make fetch-data # Fetch & cache real ETF proxy closes via yfinance -> data/*.csv.gz
make run-real   # Run 50-account x 504-day simulation on real cached ETF proxies (--no-shocks)
make verify     # Full local gate: lockfile, ruff, pytest >=85%, make run, commit & MD checks
make bench      # Reproducible 1x (50 accts) & 10x (500 accts) benchmarks -> benchmarks/results.json
make ui-build   # Typecheck & bundle React + TypeScript SPA -> src/apms/ui/dist
make ui-dev     # Hot-reload React dev server (:5173) proxying API/:8000
```
Or ingest any custom wide/long price file: `uv run python -m apms.simulation.runner --market-source csv --csv-path data/my_prices.csv --no-shocks`

---

## REST / SSE API & Operator Dashboard

Start the web dashboard & API (locally or via `docker compose --profile web up -d`):

```bash
uv run uvicorn apms.api.app:app --host 0.0.0.0 --port 8000
```

Visit **`http://localhost:8000/`** for the minimalist **React 19 + TypeScript + Tailwind Operator Console** (statically bundled at build time via Vite; zero Node.js runtime layer, keeping `248.46 MB` `VmRSS` well under Render Free's `512 MB` RAM limit) or **`http://localhost:8000/docs`** for Swagger OpenAPI:

| Endpoint | Method | Purpose |
|---|---|---|
| `/` | `GET` | React 19 Operator Console (Overview, Portfolios, Onboarding, Governance & Run) |
| `/health` | `GET` | Liveness probe (`status`, `strict_msgpack`, `llm_mode`) |
| `/ready` | `GET` | Readiness probe verifying PostgreSQL 18 + lifespan-compiled LangGraph workflow |
| `/api/v1/overview` | `GET` | Fleet KPIs, `SPY` vs `60/40` benchmark curves, macro regime & governance counts |
| `/api/v1/compliance/decisions` | `GET` | Filterable SEBI IA / FINRA compliance gate log across all client portfolios |
| `/api/v1/portfolios` | `GET` | Fleet NAV, archetype breakdown, and active client portfolio summary list |
| `/api/v1/portfolios/{id}/holdings` | `GET` | Cash ledger balance and all 12 asset holdings |
| `/api/v1/portfolios/{id}/metrics` | `GET` | Active risk profile bounds, compliance decisions, and recent orders |
| `/api/v1/portfolios/onboard` | `POST` | Onboard a new client portfolio, mandate, PG18 cash ledger & SHA-256 genesis |
| `/api/v1/simulations/run` | `POST` | Run deterministic/hybrid simulation (supports `stream=true` SSE events) |
| `/api/v1/simulations/upload-csv` | `POST` | Ingest custom CSV market prices, validate closes & persist simulation series |
| `/api/v1/approvals/pending` | `GET` | List PostgreSQL-checkpointed LangGraph `hitl_approval` interrupts |
| `/api/v1/approvals/{thread_id}/resume` | `POST` | Resume HITL thread via `Command(resume=...)` with atomic PG18 settlement |
| `/api/v1/approvals/demo-interrupt` | `POST` | Trigger a persistent demo HITL interrupt for operator approval testing |
| `/api/v1/audit/{account_id}/verify` | `GET` | Walk and verify per-account SHA-256 hash chain |

---

## Empirical Benchmarks (`benchmarks/results.json`)

Measured against isolated `postgres:18-alpine` containers on Python `3.12.10` (`macOS arm64`, `8` cores):

| Scale | Accounts | Horizon | Active Cycles | SLSQP Median | End-to-End Time | Orders Settled | Breaches / Unbalanced / Broken |
|---|---:|---:|---:|---:|---:|---:|---:|
| **1x** | `50` | `504` days | `30` | `0.507 ms` | `33.291 s` | `9,314` | `0 / 0 / 0` |
| **10x** | `500` | `504` days | `30` | `0.461 ms` | `358.137 s` | `92,896` | `0 / 0 / 0` |

- **SLSQP Throughput:** `1,888.7 solves/s` (`1x`) and `2,086.4 solves/s` (`10x`), `0` solver failures.
- **Container Memory Footprint (`apms:dev`):** `248.46 MB` `VmRSS` (`183.4 MiB` Docker working set vs. `512 MB` Render Free limit).
- **Test Coverage:** `19/19` Pytest + Hypothesis + PG18 Testcontainers suites passing at `88.28%` statement coverage.

---

## Free-Tier Cloud Deployment (`Render Free` + `Neon Free PG18`)

See [`render.yaml`](render.yaml) and [`RUNBOOK.md`](RUNBOOK.md) for configuring Neon's pooled PgBouncer `DATABASE_URL` (`prepare_threshold=None`) alongside `DIRECT_DATABASE_URL` for Alembic DDL.

---

## Repository Layout

```text
Autonomous_Portfolio_Management_System/
├── Dockerfile                 # Multi-stage uv:0.13.12 + python:3.12.13-slim-trixie non-root build
├── compose.yaml               # Local postgres:18-alpine (/var/lib/postgresql) + eval/web stack
├── render.yaml                # Free-tier Render Docker Web Service Blueprint
├── Makefile                   # make run, make test, make lint, make bench, make verify, make ui-build
├── pyproject.toml & uv.lock   # Pinned Python 3.12 dependencies & Ruff/Pytest/Coverage config
├── alembic.ini & migrations/  # PG18 schema, deferred balance trigger & 3-layer audit guards
├── .github/workflows/ci.yml   # Automated PG18 CI, coverage >=85%, Docker build & governance audit
├── benchmarks/                # Reproducible 1x & 10x benchmark harness + results.json
├── scripts/                   # check_commit_msg.py & check_md_rules.py
├── frontend/                  # React 19 + TypeScript + Tailwind v4 SPA source (compiled into src/apms/ui/dist)
├── src/apms/                  # Modular APMS Python package (config, db, audit, market, compliance, optimizer, agents, simulation, api, ui)
├── tests/                     # Hypothesis property, unit, and PG18 Testcontainers integration suites
├── ARCHITECTURE.md            # Deep architecture, SQL/locking spec & scaling profile
├── COMPLIANCE.md              # SEBI IA + FINRA Rule 2111 / Reg BI rule matrix
├── RUNBOOK.md                 # Operations, crash recovery, Neon/Render deployment & forensic audit
├── AI_AUDIT_LOG.md            # Authentic log of AI tools used & real bugs fixed
└── SUBMISSION.md              # Strict <=800-word technical submission report
```
