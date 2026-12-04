# AI Assistance Audit Log

This document records AI tools used during engineering of the **Autonomous Portfolio Management System (APMS)** alongside **authentic** bugs, faulty assumptions, API mismatches, or edge cases encountered and resolved during development and testing.

## AI Tools Used
- Google Antigravity IDE (Gemini model) — architectural planning, implementation, test generation, and verification.

## Incident Log

### Incident 1 — `ghcr.io/astral-sh/uv:0.13.12` Distroless Base Image Lacks `/bin/sh` (`Dockerfile`)
- **Buggy Assumption:** Used `FROM ghcr.io/astral-sh/uv:0.13.12 AS builder` directly for `RUN uv sync ...`.
- **Failure Observed:** `docker build --target runtime -t apms:dev .` failed with `runc run failed: unable to start container process: error during container init: exec: "/bin/sh": stat /bin/sh: no such file or directory`.
- **Root Cause:** The bare `ghcr.io/astral-sh/uv:0.13.12` tag only ships static `/uv` and `/uvx` binaries with no shell or Python runtime; additionally, copying `/app/.venv` between stages requires the `.venv` Python symlink (`/usr/local/bin/python3.12`) to match the `runtime` stage.
- **Technical Fix:** Switched `builder` to `FROM python:3.12.13-slim-trixie AS builder`, copied `uv` binaries via `COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /uvx /bin/`, and set `UV_PYTHON_DOWNLOADS=never` so `.venv` binds directly to `/usr/local/bin/python3.12` identically across `builder` and `runtime`.

### Incident 2 — Missing `greenlet` Dependency for `sqlalchemy.ext.asyncio` (`pyproject.toml`)
- **Buggy Assumption:** Specified `"sqlalchemy>=2.1.9,<2.2.0"` in `pyproject.toml` without the `[asyncio]` extra while using `sqlalchemy.ext.asyncio.create_async_engine`.
- **Failure Observed:** `uv run alembic upgrade head` failed while importing `apms.db.session` with `ImportError: The SQLAlchemy asyncio module requires that the Python 'greenlet' library is installed.`
- **Root Cause:** SQLAlchemy's async extension delegates awaitables across greenlet boundaries and omits `greenlet` unless the `[asyncio]` extra is declared.
- **Technical Fix:** Updated `pyproject.toml` to `"sqlalchemy[asyncio]>=2.1.9,<2.2.0"` and regenerated `uv.lock` so `greenlet` is deterministically pinned in both local and Docker environments.

### Incident 3 — Over-Broad Conventional Commit Regex Rejected Valid Verb `"Build"` (`scripts/check_commit_msg.py`)
- **Buggy Assumption:** Used `^(feat|...|build|...)(\([^)]+\))?:?$` with `re.IGNORECASE` on the first word, making the colon optional on `build`.
- **Failure Observed:** `uv run python scripts/check_commit_msg.py "Build market simulator stress scenarios generator"` exited `1` with `[FAIL] Conventional commit prefix forbidden: 'Build'`.
- **Root Cause:** Treating `"build"` without a colon as a conventional prefix conflicted with normal capitalized imperative English verb `"Build"`.
- **Technical Fix:** Separated `BARE_CONVENTIONAL_PREFIX_RE` (`feat|fix|chore|docs|test|refactor|revert`) from `COLON_CONVENTIONAL_PREFIX_RE` (requiring `:` for `build|ci|perf|style` and scoped prefixes), verified against all 10 stage commit messages.

### Incident 4 — Fee-Adjusted Post-Trade Weight Drift & Uninvested Cash Attribution (`slsqp.py`, `order_sizer.py`, `runner.py`)
- **Buggy Assumption:** Optimized target weights directly up to exact `max_single` boundary (`0.250000`), suppressed `< $100` `SELL` trims, and folded uninvested USD settlement cash directly into `TBILL_CASH` `current_weight`.
- **Failure Observed:** During the 50-account x 504-day simulation, `825` post-trade `has_active_mandate_breach` checks flagged tiny `0.0001`–`0.002` excesses over `max_single` (`0.250170 > 0.25`) caused by fee-reduced `post_nav`, skipped dust trims, and uninvested cash pushing `TBILL_CASH` above `max_single` (plus `STAGFLATION_SPIKE` day `400` colliding with monthly day `400`).
- **Root Cause:** Optimization at hard boundary limits leaves zero slack for transaction fees (`post_nav = pre_nav - fees`) and `ROUND_HALF_EVEN` / `ROUND_DOWN` sizing residuals; settlement USD cash is liquidity rather than ETF concentration.
- **Technical Fix:** Added `25 bps` boundary safety margin (`safety_margin=0.0025`) in `optimize_portfolio`, enabled sub-`$100` `SELL` trims whenever a holding exceeds its target cap, separated `uninvested_cash_weight` from ETF concentration in `has_active_mandate_breach`, and moved `STAGFLATION_SPIKE` to day `410` (`30` distinct cycles).

### Incident 5 — FastAPI `Form(...)` Requires Unpinned `python-multipart` (`src/apms/ui/routes.py`)
- **Buggy Assumption:** Declared `Annotated[bool, Form()]` on HTMX `application/x-www-form-urlencoded` endpoints assuming `Form(...)` only requires `python-multipart` for multipart file uploads.
- **Failure Observed:** Starting `uvicorn apms.api.app:app` failed at route registration with `RuntimeError: Form data requires "python-multipart" to be installed.`
- **Root Cause:** FastAPI unconditionally enforces `ensure_multipart_is_installed()` whenever `Form(...)` metadata is attached to any route parameter.
- **Technical Fix:** Replaced `Form(...)` with query/urlencoded body parsing via `urllib.parse.parse_qs` inside `src/apms/ui/routes.py`, preserving HTMX form compatibility without adding extra dependencies to the slim container.

### Incident 6 — Alphabetical `thread_id` Query Masked New HITL Interrupts (`src/apms/api/routes/approvals.py`)
- **Buggy Assumption:** Queried `SELECT DISTINCT thread_id FROM checkpoints ... ORDER BY thread_id DESC LIMIT 200` to find pending HITL approvals.
- **Failure Observed:** `GET /api/v1/approvals/pending` missed newly created `sim:hitl_demo_...` interrupts because 1,500 older `sim:sim_2026...` threads sorted alphabetically ahead of `sim:hitl_demo_...` (`'s' > 'h'`) and filled the `LIMIT 200` window.
- **Root Cause:** Lexicographical ordering by `thread_id` ignores checkpoint recency and scans completed threads unnecessarily.
- **Technical Fix:** Queried `checkpoint_writes WHERE channel = '__interrupt__'` grouped by `thread_id` and ordered by `MAX(checkpoint_id) DESC` (LangGraph's time-ordered UUIDv6), scanning only threads that emitted an interrupt with newest first.

### Incident 7 — `coverage.py` Dropped Trace Hooks Across SQLAlchemy `greenlet` Switches (`pyproject.toml`)
- **Buggy Assumption:** Ran `pytest --cov=src/apms` using default `coverage` thread concurrency while testing `sqlalchemy[asyncio]` async routes.
- **Failure Observed:** Coverage initially reported `83.51%` (`< 85%`) with lines immediately following `await session.execute(...)` in `health.py`, `portfolios.py`, and `ui/routes.py` marked unexecuted despite HTTP 200 test assertions passing.
- **Root Cause:** SQLAlchemy's async adapter switches execution across `greenlet` frames; without `concurrency = ["greenlet", "thread"]`, `sys.settrace` stops tracking lines resumed on `greenlet` continuations.
- **Technical Fix:** Added `concurrency = ["greenlet", "thread"]` under `[tool.coverage.run]` in `pyproject.toml`, restoring accurate `87.74%` statement coverage.

### Incident 8 — Non-`exec` Shell Wrapper Masked `uvicorn` PID 1 RSS & `SIGTERM` Delivery (`Dockerfile`)
- **Buggy Assumption:** Used `CMD ["sh", "-c", "uvicorn ..."]` without `exec` and read `/proc/1/status` `VmRSS` to measure runtime container memory.
- **Failure Observed:** Container `/proc/1/status` reported `1.45 MB` (`sh`) while `docker stats` showed `267.6 MiB` used by the child `uvicorn` process; without `exec`, `SIGTERM` also hits `/bin/sh` instead of `uvicorn` lifespan shutdown.
- **Root Cause:** `sh -c "..."` spawns a subshell as PID 1 unless `exec` replaces the shell process image.
- **Technical Fix:** Updated `Dockerfile` `CMD` to `exec uvicorn ...` so `uvicorn` runs directly as PID 1 for accurate signal handling and summed `/proc/[0-9]*/status` `VmRSS` in `benchmarks/run_benchmarks.py`.
