Submission Header: Problem 5 – Autonomous Portfolio Management System
Candidate Name: Ojaswi Gupta
Institution & Roll Identifier: Vellore Institute of Technology, Amaravati | 23BCE7914
GitHub Repository Link: https://github.com/Ojaswi-Gupta/Autonomous_Portfolio_Management_System
Target Commit Hash: 7c9cb9db96049e408dfd14e034d849df3a450f82

## 1. Problem Definition
Multi-client wealth platforms must continuously rebalance heterogeneous portfolios across shifting macro regimes without breaching mandates, double-entry parity, or audit traceability. Manual rebalancing reacts too slowly during volatility shocks, whereas unconstrained autonomous agents risk wash-sale violations, excessive turnover, fee-induced drift, or partial commits under concurrency. We solve Problem 5 with an Autonomous Portfolio Management System (APMS) simulating 504 trading days across 50 to 500 concurrent portfolios on PostgreSQL 18, combining deterministic optimization, transactional ledger settlement, and human-in-the-loop (HITL) governance.

## 2. Solution Approach with usecase
APMS pairs deterministic market regime simulation (including synthetic crash shocks near day 410) with mandate-aware rebalancing across Conservative, Moderate, and Aggressive tiers. Each cycle updates prices, evaluates drift or drawdown triggers, proposes target weights via SLSQP optimization inside a 6-node LangGraph workflow, validates compliance rules, and settles fee-adjusted orders atomically. Primary usecase: wealth advisors overseeing 50+ accounts monitor live AUM telemetry, zero-breach status, SHA-256 decision trails, and pause-resume HITL approvals for outlier turnover or drawdown mandates before capital moves.

## 3. User Interface Design
The FastAPI and Jinja2/HTMX dashboard serves a lightweight operations console on port 8000 (`/`) without frontend build steps. Advisors inspect fleet KPIs (AUM, active accounts, breaches, open HITL interrupts), drill into holdings and Sharpe/Sortino/drawdown metrics (`/accounts`, `/accounts/{id}`), inspect SHA-256 audit timelines (`/audit`), step simulation cycles, and approve or reject paused LangGraph checkpoints (`/approvals`). Pending approvals query PostgreSQL `checkpoint_writes` (`channel = '__interrupt__'`) ordered by latest checkpoint rather than alphabetically, ensuring newly interrupted threads surface immediately without extra dependencies.

## 4. System Architecture & Technical Approach
A modular Python 3.12 monolith (`uv`, SQLAlchemy asyncio, Alembic, LangGraph, PostgreSQL 18) runs across Docker Compose and Render free tier (512 MB RAM). Target allocations use vectorized SciPy SLSQP optimization backed by deterministic fallbacks when constraints tighten. Orchestration uses LangGraph state graphs (`AsyncPostgresSaver`) in deterministic mode (`llm_calls: 0`) alongside an optional structured LLM client adapter. Market ticks, positions, ledgers, transactions, and audit chains persist in PostgreSQL tables hardened with `BEFORE UPDATE/DELETE` triggers (`ledger_entries`, `audit_events`) and Pydantic schemas.

## 5. Invariants, Concurrency & Edge Conditions
Six invariants are enforced and verified across 17 property/integration tests (87.74% coverage): (1) Double-entry zero-sum parity backed by PostgreSQL triggers; (2) Pre-trade compliance (`max_single`, sector caps, cash reserve, turnover ceiling, 30-day wash-sale cooldown) plus a 25 bps SLSQP `safety_margin=0.0025` and excess-trim SELL sizing preventing fee-adjusted `post_nav` drift; (3) Per-account SHA-256 audit chains; (4) `SELECT ... FOR UPDATE` row locking eliminating double-spend races; (5) Deterministic tie-breaking fallbacks (`107` at 1x, `1095` at 10x); (6) Crash-recoverable checkpoints.

## 6. Empirical Benchmarks & Performance Metrics
Verified on Apple Silicon M-series (8 CPUs, Python 3.12.10, `postgres:18-alpine`, deterministic mode):
- **SLSQP Microbenchmark:** `1500` solves in `0.794s` (`0.507ms` median, `0.785ms` p95, `1888.7` solves/s, `0` failures) at 1x; `15000` solves in `7.189s` (`0.461ms` median, `0.742ms` p95, `2086.4` solves/s, `0` failures) at 10x.
- **1x Fleet (50 accounts, 504 days, concurrency 8):** `33.291s` (`1048.0ms`/cycle), `9314` orders settled, `24` HITL interrupts, `1602` audit events, AUM `USD 299.92M -> 318.06M`, mean CAGR `2.85%`, Sharpe `-0.0458`, Sortino `-0.0602`, worst drawdown `21.00%`, `0` breaches, `0` unbalanced tx, `0` broken chains.
- **10x Stress (500 accounts, concurrency 16):** `358.137s`, `92896` orders settled, `159` HITL interrupts, AUM `USD 2.897B -> 3.077B`, mean CAGR `2.78%`, `0` breaches, `0` unbalanced tx, `0` broken chains.
- **Reproducibility & Footprint:** Cold `make run` completes in `56.557s`; Docker Compose finishes in `1:41.47`; app `VmRSS` is `248.46 MB` (`183.4MiB / 3.825GiB`), safely below Render's `512 MB` limit.

## 7. Trade-Off Analysis & Scalability Limits
Single-process asyncio with `psycopg`/`asyncpg` pooling scales cleanly from 50 (`33.3s`) to 500 (`358.1s`) accounts (~10.76x runtime for 10x scale) under 250 MB RSS, avoiding Celery/Kafka operational overhead on Render free tier. Trade-offs: deterministic policy simulation eliminates network/LLM tail latency (`0` LLM calls); scaling beyond ~2,000 accounts or enabling live LLM calls per rebalance hits Python GIL and single-primary PostgreSQL checkpoint lock ceilings, requiring horizontal worker sharding by `account_id` and read replicas. Vectorized SLSQP (`<0.8ms` p95) keeps CPU compute light, making database checkpoint serialization the main bottleneck.

## 8. AI Assistance Audit Log (Mandatory)
AI coding assistants drafted boilerplate, migrations, tests, and refactors; human engineering audited every financial invariant, SQL trigger, and benchmark. Eight authentic issues surfaced and were resolved during builds (`AI_AUDIT_LOG.md`): distroless `uv` missing `/bin/sh`, SQLAlchemy missing `greenlet`, commit validator regex rejecting `"Build"`, fee-adjusted `post_nav` producing `825` minor `0.0001-0.002` `max_single` excesses plus day-400 shock collisions, FastAPI `Form` requiring unpinned `python-multipart`, alphabetical `LIMIT 200` hiding HITL interrupts, `coverage.py` greenlet hook drops (`83.51% -> 87.74%`), and non-`exec` shell masking PID 1 RSS (`1.45 MB` vs `248.46 MB`).
