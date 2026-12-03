.PHONY: run test lint bench check up down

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

run:
	docker compose up -d --wait db
	uv run alembic upgrade head
	uv run python -m apms.simulation.runner --accounts 50 --days 504 --mode deterministic
	uv run python -m apms.audit.verifier --verify-all-accounts

bench:
	uv run python benchmarks/run_benchmarks.py --scales 1x,10x
