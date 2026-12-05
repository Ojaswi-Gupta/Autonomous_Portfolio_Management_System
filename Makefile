.PHONY: run run-real fetch-data test lint bench check verify ui-dev ui-build up down

up:
	docker compose up -d --wait db

down:
	docker compose down

lint:
	uv run ruff check .

test:
	uv run pytest -v

check:
	uv lock --check
	uv run ruff check .
	uv run python scripts/check_md_rules.py --mode draft

fetch-data:
	docker compose up -d --wait db
	uv run python -m apms.market.seed --mode yfinance --days 504

run:
	docker compose up -d --wait db
	uv run alembic upgrade head
	uv run python -m apms.simulation.runner --accounts 50 --days 504 --mode deterministic
	uv run python -m apms.audit.verifier --verify-all-accounts

run-real:
	docker compose up -d --wait db
	uv run alembic upgrade head
	uv run python -m apms.simulation.runner --accounts 50 --days 504 --market-source yfinance --no-shocks --mode deterministic
	uv run python -m apms.audit.verifier --verify-all-accounts

ui-build:
	npm --prefix frontend ci
	npm --prefix frontend run build

ui-dev:
	npm --prefix frontend run dev

verify:
	uv lock --check
	uv run ruff check .
	npm --prefix frontend run build
	uv run pytest -v --cov=src/apms --cov-report=term-missing --cov-fail-under=85
	$(MAKE) run
	uv run python scripts/check_commit_msg.py --audit-git-log
	uv run python scripts/check_md_rules.py --mode final

bench:
	uv run python benchmarks/run_benchmarks.py --scales 1x,10x
