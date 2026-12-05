# syntax=docker/dockerfile:1.7

FROM node:22-alpine AS frontend-builder

WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend ./
RUN mkdir -p /src/apms/ui/dist && npm run build


FROM python:3.12.13-slim-trixie AS builder

COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev --no-editable --no-install-project

COPY pyproject.toml uv.lock README.md alembic.ini ./
COPY src ./src
COPY migrations ./migrations

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable


FROM python:3.12.13-slim-trixie AS runtime

RUN groupadd --system apms && useradd --system --gid apms --create-home apms

WORKDIR /app

COPY --from=builder --chown=apms:apms /app/.venv /app/.venv
COPY --from=builder --chown=apms:apms /app/src /app/src
COPY --from=frontend-builder --chown=apms:apms /src/apms/ui/dist /app/src/apms/ui/dist
COPY --from=builder --chown=apms:apms /app/alembic.ini /app/alembic.ini
COPY --from=builder --chown=apms:apms /app/migrations /app/migrations
COPY --chown=apms:apms data ./data

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LANGGRAPH_STRICT_MSGPACK=true \
    PORT=8000

USER apms

EXPOSE 8000

CMD ["sh", "-c", "exec uvicorn apms.api.app:app --host 0.0.0.0 --port ${PORT:-8000}"]
