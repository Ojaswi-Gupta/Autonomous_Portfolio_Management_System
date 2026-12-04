"""Reproducible 1x (50 accts) and 10x (500 accts) benchmark harness for APMS."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import statistics
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from alembic import command
from alembic.config import Config
from testcontainers.community.postgres import PostgresContainer

from apms.compliance.profiles import generate_client_specs
from apms.compliance.risk_profile import ClientMandate
from apms.config import Settings, get_settings
from apms.market.analytics import estimate_market_inputs
from apms.market.synthetic import generate_synthetic_market
from apms.market.universe import ASSET_CODES
from apms.optimizer.slsqp import optimize_portfolio
from apms.simulation import run_simulation

ROOT_DIR = Path(__file__).resolve().parent.parent


def _run_slsqp_microbench(accounts: int, cycles: int = 30) -> dict[str, Any]:
    """Measure pure analytical-Jacobian SLSQP throughput for (accounts * cycles) solves."""
    market_df = generate_synthetic_market(seed=42, days=504)
    ret_pivot = market_df.pivot(index="trading_day", columns="asset_code", values="daily_return")[
        list(ASSET_CODES)
    ].to_numpy()
    specs = generate_client_specs(count=accounts, seed=42)
    mandates = [
        ClientMandate(
            client_id=i + 1,
            portfolio_id=i + 1,
            external_code=s.external_code,
            archetype=s.archetype,
            consent_signed=True,
            advisory_agreement_signed=True,
            assessed_at=s.assessed_at,
            expires_at=s.expires_at,
            restricted_tickers=s.restricted_tickers,
            risk_aversion=s.risk_aversion,
            max_equity=s.max_equity,
            min_cash=s.min_cash,
            max_single=s.max_single,
            allow_hy=s.allow_hy,
            esg_only=s.esg_only,
            max_fi_duration=s.max_fi_duration,
            max_drawdown=s.max_drawdown,
        )
        for i, s in enumerate(specs)
    ]

    prev_w: list[np.ndarray | None] = [None] * accounts
    latencies_ms: list[float] = []
    failures = 0

    t0 = time.perf_counter()
    for cyc in range(cycles):
        day_idx = min(20 + cyc * 16, len(ret_pivot) - 1)
        mu, cov = estimate_market_inputs(
            ret_pivot[max(1, day_idx - 63) : day_idx + 1], macro_regime="NORMAL"
        )
        for idx, m in enumerate(mandates):
            res = optimize_portfolio(m, mu=mu, cov=cov, w_prev=prev_w[idx])
            prev_w[idx] = res.weights_array
            latencies_ms.append(res.solve_ms)
            if not res.solver_success or res.used_fallback:
                failures += 1

    total_s = time.perf_counter() - t0
    return {
        "solves": len(latencies_ms),
        "total_s": round(total_s, 3),
        "median_ms": round(statistics.median(latencies_ms), 3),
        "p95_ms": round(float(np.percentile(latencies_ms, 95)), 3),
        "solves_per_sec": round(len(latencies_ms) / max(total_s, 1e-6), 1),
        "failures": failures,
    }


def _apply_migrations(db_url: str) -> None:
    os.environ["DATABASE_URL"] = db_url
    os.environ["DIRECT_DATABASE_URL"] = db_url
    os.environ["LANGGRAPH_STRICT_MSGPACK"] = "true"
    get_settings.cache_clear()
    cfg = Config(str(ROOT_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")


def _benchmark_scale(*, accounts: int, days: int, concurrency: int) -> dict[str, Any]:
    """Run an isolated PG18 end-to-end simulation + SLSQP microbench at target scale."""
    slsqp_stats = _run_slsqp_microbench(accounts=accounts, cycles=30)

    with PostgresContainer("postgres:18-alpine", driver="psycopg") as pg:
        db_url = pg.get_connection_url()
        _apply_migrations(db_url)
        cfg = Settings(
            database_url=db_url,
            direct_database_url=db_url,
            langgraph_strict_msgpack=True,
            llm_mode="deterministic",
            max_concurrency=concurrency,
        )
        summary = asyncio.run(
            run_simulation(
                accounts=accounts,
                days=days,
                seed=42,
                mode="deterministic",
                max_concurrency=concurrency,
                inject_shocks=True,
                auto_resolve_hitl=True,
                settings=cfg,
            )
        )

    return {
        "accounts": accounts,
        "days": days,
        "concurrency": concurrency,
        "slsqp_microbench": slsqp_stats,
        "simulation": summary.to_dict(),
    }


def _measure_container_rss_mb() -> dict[str, Any]:
    """Measure live runtime container RSS MB via Docker stats on apms:dev if available."""
    check_img = subprocess.run(
        ["docker", "image", "inspect", "apms:dev"],
        capture_output=True,
        text=True,
        check=False,
    )
    if check_img.returncode != 0:
        return {"available": False, "reason": "apms:dev image not built"}

    has_compose_net = (
        subprocess.run(
            ["docker", "network", "inspect", "yubi_default"],
            capture_output=True,
            check=False,
        ).returncode
        == 0
    )
    db_host = "db" if has_compose_net else "host.docker.internal"
    net_args = ["--network", "yubi_default"] if has_compose_net else []

    cname = f"apms_bench_rss_{int(time.time())}"
    try:
        subprocess.run(
            [
                "docker",
                "run",
                "-d",
                "--rm",
                "--name",
                cname,
                *net_args,
                "-e",
                f"DATABASE_URL=postgresql+psycopg://apms:apms@{db_host}:5432/apms",
                "-e",
                f"DIRECT_DATABASE_URL=postgresql+psycopg://apms:apms@{db_host}:5432/apms",
                "-e",
                "LANGGRAPH_STRICT_MSGPACK=true",
                "-e",
                "PORT=8099",
                "apms:dev",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        # Poll /ready inside the container until lifespan finishes
        ready_ok = False
        for _ in range(20):
            probe = subprocess.run(
                [
                    "docker",
                    "exec",
                    cname,
                    "python",
                    "-c",
                    "import httpx; r=httpx.get('http://127.0.0.1:8099/ready', timeout=2.0); "
                    "assert r.status_code == 200; "
                    "httpx.get('http://127.0.0.1:8099/api/v1/portfolios', timeout=2.0)",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if probe.returncode == 0:
                ready_ok = True
                break
            time.sleep(0.5)

        rss_kb_proc = subprocess.run(
            [
                "docker",
                "exec",
                cname,
                "python",
                "-c",
                "import pathlib; "
                "total_kb = 0\n"
                "for p in pathlib.Path('/proc').glob('[0-9]*/status'):\n"
                "  try:\n"
                "    for l in p.read_text().splitlines():\n"
                "      if l.startswith('VmRSS:'): total_kb += int(l.split()[1])\n"
                "  except OSError: pass\n"
                "print(total_kb)",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        stats_proc = subprocess.run(
            ["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", cname],
            capture_output=True,
            text=True,
            check=False,
        )
        rss_mb = (
            round(int(rss_kb_proc.stdout.strip()) / 1024.0, 2)
            if rss_kb_proc.returncode == 0 and rss_kb_proc.stdout.strip().isdigit()
            else None
        )
        return {
            "available": True,
            "ready_verified": ready_ok,
            "image": "apms:dev",
            "container_rss_mb": rss_mb,
            "docker_mem_usage": stats_proc.stdout.strip(),
            "render_free_ram_limit_mb": 512,
        }
    except Exception as exc:
        return {"available": False, "reason": str(exc)}
    finally:
        subprocess.run(["docker", "rm", "-f", cname], capture_output=True, check=False)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run APMS 1x and 10x benchmarks.")
    parser.add_argument(
        "--scales",
        default="1x,10x",
        help="Comma-separated scales to run (1x, 10x).",
    )
    parser.add_argument("--days", type=int, default=504, help="Trading days horizon.")
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT_DIR / "benchmarks" / "results.json",
        help="Output JSON file path.",
    )
    args = parser.parse_args()

    scales = [s.strip().lower() for s in args.scales.split(",") if s.strip()]
    results: dict[str, Any] = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cpu_count": os.cpu_count(),
            "postgres_image": "postgres:18-alpine",
            "llm_mode": "deterministic",
        },
        "scales": {},
    }

    if "1x" in scales:
        results["scales"]["1x"] = _benchmark_scale(
            accounts=50, days=args.days, concurrency=8
        )
    if "10x" in scales:
        results["scales"]["10x"] = _benchmark_scale(
            accounts=500, days=args.days, concurrency=16
        )

    results["container_footprint"] = _measure_container_rss_mb()

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(f"[OK] Wrote benchmark results to {args.output}")
    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
