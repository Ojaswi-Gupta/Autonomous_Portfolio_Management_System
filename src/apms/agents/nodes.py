"""Async LangGraph 1.2 nodes, error handler, HITL interrupt(), and deterministic execution."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

import numpy as np
from langchain_core.runnables import RunnableConfig
from langgraph.types import Command, interrupt

from apms.agents.llm import resolve_macro_regime
from apms.agents.state import PortfolioGraphState
from apms.compliance.risk_profile import (
    ClientArchetype,
    ClientMandate,
    check_sebi_pre_advice,
)
from apms.compliance.rules import (
    ComplianceStatus,
    ProposedOrderCheck,
    evaluate_compliance,
    has_active_mandate_breach,
)
from apms.db.ledger import quantize_decimal
from apms.market.universe import ASSET_CODES
from apms.optimizer.order_sizer import size_orders_decimal
from apms.optimizer.slsqp import optimize_portfolio, safe_fallback_weights

NODE_ERROR_CONFIG_KEY = "__pregel_node_error"
MAX_REMEDIATION_ATTEMPTS = 2


def mandate_from_dict(data: dict[str, Any]) -> ClientMandate:
    """Reconstruct a ClientMandate from checkpoint-safe state dictionary."""
    return ClientMandate(
        client_id=int(data["client_id"]),
        portfolio_id=int(data["portfolio_id"]),
        external_code=str(data["external_code"]),
        archetype=ClientArchetype(str(data["archetype"])),
        consent_signed=bool(data["consent_signed"]),
        advisory_agreement_signed=bool(data["advisory_agreement_signed"]),
        assessed_at=datetime.fromisoformat(str(data["assessed_at_iso"])),
        expires_at=datetime.fromisoformat(str(data["expires_at_iso"])),
        restricted_tickers=tuple(str(t) for t in data.get("restricted_tickers", [])),
        risk_aversion=float(data["risk_aversion"]),
        max_equity=float(data["max_equity"]),
        min_cash=float(data["min_cash"]),
        max_single=float(data["max_single"]),
        allow_hy=bool(data["allow_hy"]),
        esg_only=bool(data["esg_only"]),
        max_fi_duration=float(data["max_fi_duration"]),
        max_drawdown=float(data["max_drawdown"]),
    )


def mandate_to_dict(mandate: ClientMandate) -> dict[str, Any]:
    """Serialize ClientMandate into JSON/msgpack-compatible primitives."""
    return {
        "client_id": mandate.client_id,
        "portfolio_id": mandate.portfolio_id,
        "external_code": mandate.external_code,
        "archetype": mandate.archetype.value,
        "consent_signed": mandate.consent_signed,
        "advisory_agreement_signed": mandate.advisory_agreement_signed,
        "assessed_at_iso": mandate.assessed_at.isoformat(),
        "expires_at_iso": mandate.expires_at.isoformat(),
        "restricted_tickers": list(mandate.restricted_tickers),
        "risk_aversion": mandate.risk_aversion,
        "max_equity": mandate.max_equity,
        "min_cash": mandate.min_cash,
        "max_single": mandate.max_single,
        "allow_hy": mandate.allow_hy,
        "esg_only": mandate.esg_only,
        "max_fi_duration": mandate.max_fi_duration,
        "max_drawdown": mandate.max_drawdown,
    }


def _size_and_serialize_orders(
    state: PortfolioGraphState,
    mandate: ClientMandate,
    target_weights: dict[str, float],
) -> tuple[list[dict[str, Any]], float, float]:
    snapshot = state["portfolio_snapshot"]
    market = state["market_inputs"]
    current_cash = quantize_decimal(snapshot["current_cash"])
    current_qty = {
        c: quantize_decimal(snapshot.get("current_quantities", {}).get(c, "0"))
        for c in ASSET_CODES
    }
    prices = {c: quantize_decimal(market["prices"][c]) for c in ASSET_CODES}

    sizing = size_orders_decimal(
        current_cash=current_cash,
        current_quantities=current_qty,
        target_weights=target_weights,
        prices=prices,
        min_cash_ratio=mandate.min_cash,
    )

    run_id = state["run_id"]
    acct = state["external_code"]
    cycle_idx = int(state["cycle_idx"])

    serialized_orders = [
        {
            "asset_code": o.asset_code,
            "side": o.side,
            "quantity": str(o.quantity),
            "limit_price": str(o.limit_price),
            "filled_price": str(o.filled_price),
            "notional": str(o.notional),
            "slippage_fee": str(o.slippage_fee),
            "brokerage_fee": str(o.brokerage_fee),
            "total_fee": str(o.total_fee),
            "idempotency_key": f"order:{run_id}:{acct}:{cycle_idx}:{o.asset_code}",
        }
        for o in sizing.orders
    ]
    nav_float = max(float(snapshot["nav"]), 1.0)
    trade_cost_ratio = float(sizing.total_fees) / nav_float
    return serialized_orders, sizing.post_trade_cash_weight, trade_cost_ratio


async def macro_regime_node(state: PortfolioGraphState) -> dict[str, Any]:
    """Emit or pass through macro-regime priors for the current cycle."""
    existing = state.get("macro_regime")
    if existing and existing.get("regime"):
        return {
            "macro_regime": existing,
            "audit_notes": [{"node": "macro_regime", "regime": existing["regime"]}],
        }

    market = state.get("market_inputs", {})
    out = await resolve_macro_regime(
        equity_20d_ret=float(market.get("equity_20d_ret", 0.0)),
        fi_20d_ret=float(market.get("fi_20d_ret", 0.0)),
        realized_vol_20d=float(market.get("realized_vol_20d", 0.12)),
        shock_label=market.get("shock_label"),
        allow_live_call=bool(market.get("allow_live_llm", False)),
    )
    regime_dict = out.model_dump()
    return {
        "macro_regime": regime_dict,
        "audit_notes": [{"node": "macro_regime", "regime": regime_dict["regime"]}],
    }


async def drift_monitor_node(
    state: PortfolioGraphState,
) -> Command[Literal["optimizer", "safe_fallback"]]:
    """Inspect SEBI profile status, stale prices, active breaches, and drawdown."""
    if state.get("simulate_node_error"):
        raise RuntimeError("Simulated node failure in drift_monitor_node.")

    mandate = mandate_from_dict(state["mandate"])
    as_of = datetime.fromisoformat(state["as_of_iso"])
    sebi_issues = check_sebi_pre_advice(mandate, as_of)
    snapshot = state["portfolio_snapshot"]
    cur_weights: dict[str, float] = snapshot.get("current_weights", {})
    has_stale = bool(state.get("market_inputs", {}).get("has_stale_prices", False))
    drawdown = float(snapshot.get("current_drawdown", 0.0))
    active_breach = has_active_mandate_breach(mandate, cur_weights)

    drift_info = {
        "sebi_valid": len(sebi_issues) == 0,
        "sebi_issues": [code for code, _ in sebi_issues],
        "has_stale_prices": has_stale,
        "drawdown_breached": drawdown >= mandate.max_drawdown,
        "active_mandate_breach": active_breach,
    }

    if sebi_issues:
        return Command(
            update={
                "drift_status": drift_info,
                "compliance_verdict": {
                    "status": ComplianceStatus.REJECT.value,
                    "rule_ids": [code for code, _ in sebi_issues],
                    "reason": "; ".join(msg for _, msg in sebi_issues),
                    "policy_version": "2026.1",
                },
                "audit_notes": [{"node": "drift_monitor", "action": "sebi_blocked"}],
            },
            goto="safe_fallback",
        )

    return Command(
        update={
            "drift_status": drift_info,
            "remediation_attempts": int(state.get("remediation_attempts", 0)),
            "audit_notes": [{"node": "drift_monitor", "action": "proceed_optimize"}],
        },
        goto="optimizer",
    )


async def optimizer_node(state: PortfolioGraphState) -> dict[str, Any]:
    """Run analytical-Jacobian SLSQP optimization and Decimal order sizing."""
    mandate = mandate_from_dict(state["mandate"])
    market = state["market_inputs"]
    snapshot = state["portfolio_snapshot"]

    mu = np.asarray(market["mu"], dtype=np.float64)
    cov = np.asarray(market["cov"], dtype=np.float64)
    cur_weights: dict[str, float] = snapshot.get("current_weights", {})
    w_prev = (
        np.array([float(cur_weights.get(c, 0.0)) for c in ASSET_CODES], dtype=np.float64)
        if cur_weights
        else None
    )

    opt_res = optimize_portfolio(mandate, mu=mu, cov=cov, w_prev=w_prev)
    orders, post_cash_w, trade_cost_ratio = _size_and_serialize_orders(
        state, mandate, opt_res.weights
    )

    return {
        "target_weights": opt_res.weights,
        "proposed_orders": orders,
        "post_trade_cash_weight": post_cash_w,
        "projected_trade_cost_ratio": trade_cost_ratio,
        "used_fallback": opt_res.used_fallback,
        "audit_notes": [
            {
                "node": "optimizer",
                "solve_ms": round(opt_res.solve_ms, 3),
                "used_fallback": opt_res.used_fallback,
                "order_count": len(orders),
            }
        ],
    }


async def compliance_gate_node(
    state: PortfolioGraphState,
) -> Command[Literal["execution", "hitl_approval", "remediation", "safe_fallback"]]:
    """Enforce non-bypassable deterministic SEBI IA + FINRA Rule 2111 checks."""
    mandate = mandate_from_dict(state["mandate"])
    as_of = datetime.fromisoformat(state["as_of_iso"])
    snapshot = state["portfolio_snapshot"]
    raw_orders = state.get("proposed_orders", [])

    order_checks = [
        ProposedOrderCheck(
            asset_code=str(o["asset_code"]),
            side=str(o["side"]),
            quantity=float(Decimal(str(o["quantity"]))),
            notional=float(Decimal(str(o["notional"]))),
            fee_total=float(Decimal(str(o["total_fee"]))),
        )
        for o in raw_orders
    ]

    verdict = evaluate_compliance(
        mandate,
        current_weights=snapshot.get("current_weights", {}),
        proposed_weights=state["target_weights"],
        as_of=as_of,
        current_drawdown=float(snapshot.get("current_drawdown", 0.0)),
        annualized_turnover=float(snapshot.get("annualized_turnover", 0.0)),
        cumulative_cost_ratio=float(snapshot.get("cumulative_cost_ratio", 0.0)),
        projected_trade_cost_ratio=float(state.get("projected_trade_cost_ratio", 0.0)),
        proposed_orders=order_checks,
        post_trade_cash_weight=float(state.get("post_trade_cash_weight", 0.0)),
    )

    verdict_dict = {
        "status": verdict.status.value,
        "rule_ids": verdict.rule_ids,
        "measured": verdict.measured,
        "limits": verdict.limits,
        "policy_version": verdict.policy_version,
        "reason": verdict.reason,
    }

    if verdict.status == ComplianceStatus.PASS:
        return Command(
            update={
                "compliance_verdict": verdict_dict,
                "audit_notes": [{"node": "compliance_gate", "status": "PASS"}],
            },
            goto="execution",
        )

    if verdict.status == ComplianceStatus.ESCALATE_HITL:
        return Command(
            update={
                "compliance_verdict": verdict_dict,
                "audit_notes": [{"node": "compliance_gate", "status": "ESCALATE_HITL"}],
            },
            goto="hitl_approval",
        )

    attempts = int(state.get("remediation_attempts", 0))
    if attempts < MAX_REMEDIATION_ATTEMPTS and not any(
        r.startswith("SEBI_") or r == "FINRA_DRIFT_DEADBAND" for r in verdict.rule_ids
    ):
        return Command(
            update={
                "compliance_verdict": verdict_dict,
                "audit_notes": [
                    {"node": "compliance_gate", "status": "REJECT", "rules": verdict.rule_ids}
                ],
            },
            goto="remediation",
        )

    return Command(
        update={
            "compliance_verdict": verdict_dict,
            "audit_notes": [
                {"node": "compliance_gate", "status": "SAFE_FALLBACK", "rules": verdict.rule_ids}
            ],
        },
        goto="safe_fallback",
    )


async def remediation_node(state: PortfolioGraphState) -> dict[str, Any]:
    """Compute defensive remediated target weights when compliance rejects initial proposal."""
    mandate = mandate_from_dict(state["mandate"])
    safe_arr = safe_fallback_weights(mandate)
    safe_weights = {code: float(safe_arr[i]) for i, code in enumerate(ASSET_CODES)}
    orders, post_cash_w, trade_cost_ratio = _size_and_serialize_orders(state, mandate, safe_weights)
    attempts = int(state.get("remediation_attempts", 0)) + 1

    return {
        "target_weights": safe_weights,
        "proposed_orders": orders,
        "post_trade_cash_weight": post_cash_w,
        "projected_trade_cost_ratio": trade_cost_ratio,
        "remediation_attempts": attempts,
        "used_fallback": True,
        "audit_notes": [{"node": "remediation", "attempt": attempts}],
    }


async def hitl_approval_node(
    state: PortfolioGraphState,
) -> Command[Literal["execution", "safe_fallback"]]:
    """Pause graph execution for advisor HITL approval using pure LangGraph interrupt()."""
    verdict = state.get("compliance_verdict", {})
    payload = {
        "run_id": state["run_id"],
        "cycle_idx": state["cycle_idx"],
        "external_code": state["external_code"],
        "portfolio_id": state["portfolio_id"],
        "rule_ids": verdict.get("rule_ids", ["CB_DRAWDOWN_ESCALATION"]),
        "reason": verdict.get("reason", "Drawdown breach requires advisor approval."),
        "target_weights": state.get("target_weights", {}),
        "order_count": len(state.get("proposed_orders", [])),
    }

    # NEVER wrap interrupt() in try/except Exception
    decision = interrupt(payload)

    approved = (
        bool(decision.get("approved", False))
        if isinstance(decision, dict)
        else bool(decision)
    )
    next_node: Literal["execution", "safe_fallback"] = "execution" if approved else "safe_fallback"
    return Command(
        update={
            "hitl_decision": decision if isinstance(decision, dict) else {"approved": approved},
            "audit_notes": [{"node": "hitl_approval", "approved": approved}],
        },
        goto=next_node,
    )


async def safe_fallback_node(state: PortfolioGraphState) -> dict[str, Any]:
    """Hold current positions safely with zero new non-compliant trades."""
    cur_weights: dict[str, float] = state.get("portfolio_snapshot", {}).get("current_weights", {})
    return {
        "target_weights": cur_weights,
        "proposed_orders": [],
        "execution_status": "SKIPPED_SAFE_FALLBACK",
        "executed_order_keys": [],
        "used_fallback": True,
        "audit_notes": [{"node": "safe_fallback", "status": "held_safely"}],
    }


async def execution_node(
    state: PortfolioGraphState,
    config: RunnableConfig,
) -> dict[str, Any]:
    """Settle approved orders using state-derived deterministic idempotency keys."""
    orders = state.get("proposed_orders", [])
    order_keys = [str(o["idempotency_key"]) for o in orders]

    configurable = config.get("configurable", {})
    executor = configurable.get("order_executor")
    if executor is not None and orders:
        await executor(state=state, orders=orders)

    status = "EXECUTED" if orders else "NO_OP_BALANCED"
    return {
        "execution_status": status,
        "executed_order_keys": order_keys,
        "audit_notes": [{"node": "execution", "status": status, "orders": len(orders)}],
    }


async def audit_summary_node(state: PortfolioGraphState) -> dict[str, Any]:
    """Emit final cycle telemetry entry after execution or safe fallback."""
    return {
        "audit_notes": [
            {
                "node": "audit_summary",
                "execution_status": state.get("execution_status", "UNKNOWN"),
                "executed_count": len(state.get("executed_order_keys", [])),
                "used_fallback": bool(state.get("used_fallback", False)),
            }
        ]
    }


async def node_error_handler(
    state: PortfolioGraphState,
    config: RunnableConfig,
) -> Command[Literal["safe_fallback"]]:
    """Node-level error handler capturing failure context and routing to safe_fallback."""
    node_err = config.get("configurable", {}).get(NODE_ERROR_CONFIG_KEY)
    err_text = (
        f"{getattr(node_err, 'node', 'unknown')}: {getattr(node_err, 'error', 'unknown error')}"
        if node_err is not None
        else "Unknown node failure"
    )
    return Command(
        update={
            "errors": [err_text],
            "audit_notes": [{"node": "error_handler", "error": err_text}],
        },
        goto="safe_fallback",
    )
