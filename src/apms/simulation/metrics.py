"""Quantitative portfolio metrics and PostgreSQL financial invariant verification."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apms.audit.verifier import verify_all_accounts

RISK_FREE_ANNUAL = 0.04


@dataclass(frozen=True, slots=True)
class PortfolioMetrics:
    """Risk-adjusted return and compliance metrics for a single portfolio over the horizon."""

    external_code: str
    archetype: str
    initial_nav: float
    final_nav: float
    total_return: float
    cagr: float
    annualized_vol: float
    sharpe: float
    sortino: float
    max_drawdown: float
    annualized_turnover: float
    total_fees: float
    orders_executed: int


@dataclass(frozen=True, slots=True)
class SimulationSummary:
    """Fleet-wide quantitative, invariant, and latency summary for a simulation run."""

    run_id: str
    accounts: int
    trading_days: int
    active_cycles: int
    llm_mode: str
    llm_calls: int
    total_elapsed_s: float
    avg_cycle_ms: float
    orders_settled: int
    hitl_interrupts: int
    fallbacks_triggered: int
    compliance_breaches: int
    unbalanced_tx: int
    broken_audit_chains: int
    total_audit_events: int
    fleet_initial_aum: float
    fleet_final_aum: float
    mean_cagr: float
    mean_sharpe: float
    mean_sortino: float
    worst_max_drawdown: float
    mean_annualized_turnover: float
    drained_early: bool
    archetype_metrics: dict[str, dict[str, float]]

    def to_dict(self) -> dict[str, Any]:
        """Serialize summary to a JSON-safe dictionary."""
        return asdict(self)


def compute_portfolio_metrics(
    *,
    external_code: str,
    archetype: str,
    nav_series: list[float],
    annualized_turnover: float,
    total_fees: float,
    orders_executed: int,
) -> PortfolioMetrics:
    """Compute CAGR, Volatility, Sharpe, Sortino, and Max Drawdown from daily NAVs."""
    arr = np.asarray(nav_series, dtype=np.float64)
    if len(arr) < 2:
        val = float(arr[0]) if len(arr) == 1 else 0.0
        return PortfolioMetrics(
            external_code=external_code,
            archetype=archetype,
            initial_nav=val,
            final_nav=val,
            total_return=0.0,
            cagr=0.0,
            annualized_vol=0.0,
            sharpe=0.0,
            sortino=0.0,
            max_drawdown=0.0,
            annualized_turnover=annualized_turnover,
            total_fees=total_fees,
            orders_executed=orders_executed,
        )

    initial_nav = float(arr[0])
    final_nav = float(arr[-1])
    total_return = (final_nav / initial_nav) - 1.0 if initial_nav > 0 else 0.0
    years = max(len(arr) - 1, 1) / 252.0
    cagr = (final_nav / initial_nav) ** (1.0 / years) - 1.0 if initial_nav > 0 else 0.0

    daily_ret = np.diff(arr) / np.maximum(arr[:-1], 1e-12)
    daily_rf = RISK_FREE_ANNUAL / 252.0
    excess_daily = daily_ret - daily_rf

    vol = float(np.std(daily_ret, ddof=1) * math.sqrt(252.0)) if len(daily_ret) > 1 else 0.0
    mean_excess_ann = float(np.mean(excess_daily) * 252.0)
    sharpe = mean_excess_ann / vol if vol > 1e-9 else 0.0

    downside = np.minimum(excess_daily, 0.0)
    downside_dev = float(np.sqrt(np.mean(downside**2)) * math.sqrt(252.0))
    sortino = mean_excess_ann / downside_dev if downside_dev > 1e-9 else 0.0

    running_peak = np.maximum.accumulate(arr)
    drawdowns = (running_peak - arr) / np.maximum(running_peak, 1e-12)
    max_dd = float(np.max(drawdowns))

    return PortfolioMetrics(
        external_code=external_code,
        archetype=archetype,
        initial_nav=initial_nav,
        final_nav=final_nav,
        total_return=total_return,
        cagr=cagr,
        annualized_vol=vol,
        sharpe=sharpe,
        sortino=sortino,
        max_drawdown=max_dd,
        annualized_turnover=annualized_turnover,
        total_fees=total_fees,
        orders_executed=orders_executed,
    )


async def verify_database_invariants(session: AsyncSession) -> dict[str, int]:
    """Query PostgreSQL 18 to assert 0 unbalanced tx, 0 compliance breaches, intact chains."""
    unbalanced_res = await session.execute(
        text(
            """
            SELECT COUNT(*) FROM (
                SELECT transaction_id
                FROM ledger_postings
                GROUP BY transaction_id
                HAVING SUM(CASE WHEN side = 'DEBIT' THEN amount ELSE 0 END)
                    <> SUM(CASE WHEN side = 'CREDIT' THEN amount ELSE 0 END)
            ) unbalanced
            """
        )
    )
    unbalanced_tx = int(unbalanced_res.scalar_one())

    # An executed order whose portfolio+cycle did not receive PASS (or approved HITL) is a breach
    breach_res = await session.execute(
        text(
            """
            SELECT COUNT(*)
            FROM orders o
            WHERE o.status = 'FILLED'
              AND NOT EXISTS (
                  SELECT 1
                  FROM compliance_decisions cd
                  WHERE cd.portfolio_id = o.portfolio_id
                    AND cd.cycle_id = o.cycle_id
                    AND cd.verdict = 'PASS'
              )
            """
        )
    )
    compliance_breaches = int(breach_res.scalar_one())

    chain_results = await verify_all_accounts(session)
    broken_chains = sum(1 for r in chain_results if not r.intact)
    total_audit_events = sum(r.event_count for r in chain_results)

    return {
        "unbalanced_tx": unbalanced_tx,
        "compliance_breaches": compliance_breaches,
        "broken_audit_chains": broken_chains,
        "total_audit_events": total_audit_events,
    }
