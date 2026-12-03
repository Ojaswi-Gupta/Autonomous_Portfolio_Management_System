"""Typed LangGraph 1.2 state schema with explicit reducers and msgpack-safe primitives."""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class PortfolioGraphState(TypedDict, total=False):
    """Checkpointable, JSON/msgpack-serializable state for one client rebalance cycle."""

    # Run & account identifiers
    run_id: str
    cycle_idx: int
    trading_day: int
    as_of_iso: str
    portfolio_id: int
    client_id: int
    external_code: str

    # Serialized ClientMandate + macro view + market inputs
    mandate: dict[str, Any]
    macro_regime: dict[str, Any]
    market_inputs: dict[str, Any]
    portfolio_snapshot: dict[str, Any]

    # Node working fields
    drift_status: dict[str, Any]
    target_weights: dict[str, float]
    proposed_orders: list[dict[str, Any]]
    post_trade_cash_weight: float
    projected_trade_cost_ratio: float
    compliance_verdict: dict[str, Any]
    remediation_attempts: int
    hitl_decision: dict[str, Any] | None
    execution_status: str
    executed_order_keys: list[str]
    used_fallback: bool
    simulate_node_error: bool

    # Explicit additive reducers
    audit_notes: Annotated[list[dict[str, Any]], operator.add]
    errors: Annotated[list[str], operator.add]
