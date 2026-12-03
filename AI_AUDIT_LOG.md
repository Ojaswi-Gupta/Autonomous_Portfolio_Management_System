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
