"""End-to-end 50-account x 504-day simulation runner and quantitative metrics."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from apms.simulation.metrics import (
    PortfolioMetrics,
    SimulationSummary,
    compute_portfolio_metrics,
    verify_database_invariants,
)

if TYPE_CHECKING:
    from apms.simulation.runner import run_simulation


def __getattr__(name: str) -> Any:
    if name == "run_simulation":
        from apms.simulation import runner

        return runner.run_simulation
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "PortfolioMetrics",
    "SimulationSummary",
    "compute_portfolio_metrics",
    "run_simulation",
    "verify_database_invariants",
]
