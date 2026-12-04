# Autonomous Portfolio Management System (APMS)

**Yubi Engineering Campus Challenge — Problem Statement 5**

APMS is a multi-agent portfolio management system engineered to manage **50 distinct client accounts** continuously across **504 trading days (2 years)** with **zero compliance breaches**, **exact double-entry Decimal settlement**, and **per-account SHA-256 hash-chained audit logs** backed by PostgreSQL 18.

## Core Architecture

```text
Market Data (12-Asset Universe + 6 Shocks)
   │
   ▼
LangGraph 1.2 Control Plane (AsyncPostgresSaver + TimeoutPolicy + HITL Interrupts)
   ├── macro_regime_node (Deterministic offline default | Optional Groq/Gemini hybrid)
   ├── drift_monitor_node (Mandate drift, profile expiry, drawdown, stale price guards)
   ├── optimizer_node (Analytical-Jacobian SciPy SLSQP + Decimal ROUND_HALF_EVEN sizer)
   ├── compliance_gate_node (SEBI IA + FINRA Rule 2111 / Reg BI deterministic gate)
   ├── execution_node (Sorted FOR UPDATE locks + double-entry ledger + idempotency key)
   └── audit_summary_node (Per-account advisory lock + SHA-256 canonical JSON chain)
```

## Quick Start (Bootstrap Preview)

> Note: Full database migrations, simulation runner, FastAPI API, and dashboard endpoints are added incrementally across upcoming implementation increments.

```bash
# 1. Start PostgreSQL 18 container & apply migrations
docker compose up -d --wait db
uv run alembic upgrade head

# 2. Seed deterministic 12-asset x 504-day market data (6,048 rows)
uv run python -m apms.market.seed --mode synthetic --seed 42 --days 504

# 3. Verify dependency lock, lint, and Markdown rules
make check

# 4. Run full 50-account x 504-day simulation (< 45s) & start API/Dashboard
make run
uv run uvicorn apms.api.app:app --host 0.0.0.0 --port 8000
```

## REST / SSE API & Operator Dashboard

Start the web server and visit `http://localhost:8000/` for the **Jinja2 + HTMX + Chart.js Operator Console** (zero Node build layer, `< 512 MB` RAM footprint) or `http://localhost:8000/docs` for Swagger OpenAPI:

| Endpoint | Method | Purpose |
|---|---|---|
| `/` | `GET` | Operator Dashboard (Fleet AUM, Archetypes, Drift, Compliance Log, HITL Queue, Hash-Chain Verifier) |
| `/health` | `GET` | Liveness probe (`status`, `LANGGRAPH_STRICT_MSGPACK`, `llm_mode`) |
| `/ready` | `GET` | Readiness probe verifying PostgreSQL 18 + compiled LangGraph workflow |
| `/api/v1/portfolios` | `GET` | Fleet NAV, archetype breakdown, and 50-account summary list |
| `/api/v1/portfolios/{id}/holdings` | `GET` | Cash balance and all 12 asset holdings |
| `/api/v1/portfolios/{id}/metrics` | `GET` | Active risk profile bounds, compliance decisions, and orders |
| `/api/v1/simulations/run` | `POST` | Run deterministic/hybrid simulation (supports `stream=true` SSE events) |
| `/api/v1/approvals/pending` | `GET` | List PostgreSQL-checkpointed LangGraph `hitl_approval` interrupts |
| `/api/v1/approvals/{thread_id}/resume` | `POST` | Resume HITL thread via `Command(resume=...)` with atomic PG18 settlement |
| `/api/v1/audit/{account_id}/verify` | `GET` | Walk and verify per-account SHA-256 hash chain |

## Repository Layout

```text
Autonomous_Portfolio_Management_System/
├── Dockerfile               # Multi-stage uv 0.13.12 + python:3.12.13-slim-trixie non-root build
├── compose.yaml             # Local PostgreSQL 18 (mounted at /var/lib/postgresql) + app stack
├── Makefile                 # make run, make test, make lint, make bench, make check
├── pyproject.toml           # Pinned Python 3.12 dependencies, Ruff & Pytest config
├── uv.lock                  # Reproducible dependency lockfile
├── scripts/                 # Commit governance and Markdown validation scripts
├── src/apms/                # Core APMS Python package
├── SUBMISSION.md            # Strict <=800-word technical submission report
└── AI_AUDIT_LOG.md          # Authentic log of AI assumptions, bugs, and fixes
```
