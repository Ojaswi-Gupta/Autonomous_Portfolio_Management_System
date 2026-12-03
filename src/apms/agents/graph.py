"""Async LangGraph 1.2 state graph builder with TimeoutPolicy, RetryPolicy, and RunControl."""

from __future__ import annotations

from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import RunControl
from langgraph.types import RetryPolicy, TimeoutPolicy

from apms.agents.nodes import (
    audit_summary_node,
    compliance_gate_node,
    drift_monitor_node,
    execution_node,
    hitl_approval_node,
    macro_regime_node,
    node_error_handler,
    optimizer_node,
    remediation_node,
    safe_fallback_node,
)
from apms.agents.state import PortfolioGraphState


def is_transient_error(exc: Exception) -> bool:
    """Retry only transient I/O or timeout failures; never retry interrupts or logic errors."""
    return isinstance(exc, (TimeoutError, ConnectionError, OSError))


DEFAULT_TIMEOUT_POLICY = TimeoutPolicy(run_timeout=30.0, idle_timeout=10.0)
DEFAULT_RETRY_POLICY = RetryPolicy(max_attempts=3, retry_on=is_transient_error)


def build_portfolio_graph(
    checkpointer: BaseCheckpointSaver[Any] | None = None,
):
    """Compile the async LangGraph 1.2 portfolio management workflow once per worker."""
    builder = StateGraph(PortfolioGraphState)

    builder.add_node(
        "macro_regime",
        macro_regime_node,
        timeout=DEFAULT_TIMEOUT_POLICY,
        retry_policy=DEFAULT_RETRY_POLICY,
        error_handler=node_error_handler,
    )
    builder.add_node(
        "drift_monitor",
        drift_monitor_node,
        timeout=DEFAULT_TIMEOUT_POLICY,
        retry_policy=DEFAULT_RETRY_POLICY,
        error_handler=node_error_handler,
    )
    builder.add_node(
        "optimizer",
        optimizer_node,
        timeout=DEFAULT_TIMEOUT_POLICY,
        retry_policy=DEFAULT_RETRY_POLICY,
        error_handler=node_error_handler,
    )
    builder.add_node(
        "compliance_gate",
        compliance_gate_node,
        timeout=DEFAULT_TIMEOUT_POLICY,
        error_handler=node_error_handler,
    )
    builder.add_node(
        "remediation",
        remediation_node,
        timeout=DEFAULT_TIMEOUT_POLICY,
        error_handler=node_error_handler,
    )
    builder.add_node(
        "hitl_approval",
        hitl_approval_node,
    )
    builder.add_node(
        "safe_fallback",
        safe_fallback_node,
        timeout=DEFAULT_TIMEOUT_POLICY,
    )
    builder.add_node(
        "execution",
        execution_node,
        timeout=DEFAULT_TIMEOUT_POLICY,
        retry_policy=DEFAULT_RETRY_POLICY,
        error_handler=node_error_handler,
    )
    builder.add_node(
        "audit_summary",
        audit_summary_node,
        timeout=DEFAULT_TIMEOUT_POLICY,
    )

    builder.add_edge(START, "macro_regime")
    builder.add_edge("macro_regime", "drift_monitor")
    builder.add_edge("optimizer", "compliance_gate")
    builder.add_edge("remediation", "compliance_gate")
    builder.add_edge("execution", "audit_summary")
    builder.add_edge("safe_fallback", "audit_summary")
    builder.add_edge("audit_summary", END)

    return builder.compile(checkpointer=checkpointer)


def make_thread_id(*, run_id: str, external_code: str, cycle_idx: int) -> str:
    """Construct deterministic server-side composite thread_id for LangGraph checkpointing."""
    return f"sim:{run_id}:acct:{external_code}:cycle:{cycle_idx}"


def build_run_config(
    *,
    thread_id: str,
    order_executor: Any | None = None,
    recursion_limit: int = 25,
) -> RunnableConfig:
    """Build RunnableConfig enforcing bounded recursion_limit and optional executor."""
    configurable: dict[str, Any] = {"thread_id": thread_id}
    if order_executor is not None:
        configurable["order_executor"] = order_executor
    return {
        "configurable": configurable,
        "recursion_limit": recursion_limit,
    }


def create_run_control() -> RunControl:
    """Return a cooperative RunControl handle for SIGTERM/SIGINT draining."""
    return RunControl()
