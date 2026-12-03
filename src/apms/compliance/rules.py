"""Non-bypassable deterministic SEBI IA + FINRA Rule 2111 / Reg BI compliance gate."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from apms.compliance.risk_profile import ClientMandate, check_sebi_pre_advice
from apms.db.models import ComplianceDecision
from apms.market.universe import ASSET_BY_CODE, ASSET_CODES

POLICY_VERSION = "2026.1"
FINRA_MAX_ANNUAL_TURNOVER = 6.0
FINRA_MAX_COST_TO_EQUITY = 0.20
FINRA_MIN_DRIFT_DEADBAND = 0.015


class ComplianceStatus(StrEnum):
    """Deterministic verdict returned by the compliance gate."""

    PASS = "PASS"
    REJECT = "REJECT"
    ESCALATE_HITL = "ESCALATE_HITL"


@dataclass(frozen=True, slots=True)
class ProposedOrderCheck:
    """Order-level fields checked during post-trade validation."""

    asset_code: str
    side: str
    quantity: float
    notional: float
    fee_total: float


@dataclass(frozen=True, slots=True)
class ComplianceVerdict:
    """Structured regulatory verdict with measured metrics and policy thresholds."""

    status: ComplianceStatus
    rule_ids: list[str]
    measured: dict[str, Any]
    limits: dict[str, Any]
    policy_version: str
    reason: str


def _extract_portfolio_metrics(weights: Mapping[str, float]) -> dict[str, float]:
    total_w = 0.0
    equity_w = 0.0
    hy_w = 0.0
    non_esg_w = 0.0
    cash_w = float(weights.get("TBILL_CASH", 0.0))
    duration = 0.0
    max_single = 0.0

    for code, raw_w in weights.items():
        w = float(raw_w)
        total_w += w
        if w > max_single:
            max_single = w
        spec = ASSET_BY_CODE.get(code)
        if spec is None:
            continue
        if spec.is_equity:
            equity_w += w
        if spec.is_hy:
            hy_w += w
        if not spec.esg_eligible:
            non_esg_w += w
        duration += w * spec.duration

    return {
        "sum_weights": total_w,
        "equity_weight": equity_w,
        "hy_weight": hy_w,
        "non_esg_weight": non_esg_w,
        "cash_weight": cash_w,
        "portfolio_duration": duration,
        "max_single_weight": max_single,
    }


def has_active_mandate_breach(
    mandate: ClientMandate,
    current_weights: Mapping[str, float],
    *,
    uninvested_cash_weight: float = 0.0,
) -> bool:
    """Return True if current holdings currently violate any mandate ceiling."""
    if not current_weights:
        return False
    m = _extract_portfolio_metrics(current_weights)
    if abs((m["sum_weights"] + float(uninvested_cash_weight)) - 1.0) > 1e-3:
        return False
    if m["equity_weight"] > mandate.max_equity + 1e-5:
        return True
    if m["portfolio_duration"] > mandate.max_fi_duration + 1e-5:
        return True
    if m["max_single_weight"] > mandate.max_single + 1e-5:
        return True
    if not mandate.allow_hy and m["hy_weight"] > 1e-6:
        return True
    if mandate.esg_only and m["non_esg_weight"] > 1e-6:
        return True
    if (m["cash_weight"] + float(uninvested_cash_weight)) < mandate.min_cash - 1e-5:
        return True
    return any(float(current_weights.get(t, 0.0)) > 1e-6 for t in mandate.restricted_tickers)


def evaluate_compliance(
    mandate: ClientMandate,
    *,
    current_weights: Mapping[str, float],
    proposed_weights: Mapping[str, float],
    as_of: datetime,
    current_drawdown: float = 0.0,
    annualized_turnover: float = 0.0,
    cumulative_cost_ratio: float = 0.0,
    projected_trade_cost_ratio: float = 0.0,
    proposed_orders: Sequence[ProposedOrderCheck] | None = None,
    post_trade_cash_weight: float | None = None,
) -> ComplianceVerdict:
    """Evaluate pre-trade and post-trade suitability under SEBI IA + FINRA Rule 2111."""
    reject_rules: list[str] = []
    reject_reasons: list[str] = []

    # 1. SEBI IA Pre-Advice Gate
    for rule_id, msg in check_sebi_pre_advice(mandate, as_of):
        reject_rules.append(rule_id)
        reject_reasons.append(msg)

    # 2. Structural weight sanity, zero shorting, zero leverage
    unknown_assets = [c for c in proposed_weights if c not in ASSET_BY_CODE]
    if unknown_assets:
        reject_rules.append("MANDATE_INVALID_ASSET")
        reject_reasons.append(f"Unknown asset codes in proposal: {unknown_assets}")

    bad_numbers = [
        c for c, w in proposed_weights.items() if not math.isfinite(float(w))
    ]
    if bad_numbers:
        reject_rules.append("MANDATE_NON_FINITE_WEIGHT")
        reject_reasons.append(f"Non-finite weights for assets: {bad_numbers}")
        return ComplianceVerdict(
            status=ComplianceStatus.REJECT,
            rule_ids=reject_rules,
            measured={"non_finite_assets": bad_numbers},
            limits={},
            policy_version=POLICY_VERSION,
            reason="; ".join(reject_reasons),
        )

    neg_assets = [c for c, w in proposed_weights.items() if float(w) < -1e-9]
    over_one_assets = [c for c, w in proposed_weights.items() if float(w) > 1.0 + 1e-6]
    if neg_assets or over_one_assets:
        reject_rules.append("MANDATE_NO_SHORT_NO_LEVERAGE")
        reject_reasons.append(
            f"Negative or >100% weights forbidden: neg={neg_assets}, over={over_one_assets}"
        )

    metrics = _extract_portfolio_metrics(proposed_weights)
    if abs(metrics["sum_weights"] - 1.0) > 1e-4:
        reject_rules.append("MANDATE_SUM_WEIGHTS")
        reject_reasons.append(
            f"Proposed weights sum to {metrics['sum_weights']:.6f}, expected 1.0."
        )

    # 3. Customer-Specific Mandate Bounds
    if metrics["equity_weight"] > mandate.max_equity + 1e-5:
        reject_rules.append("MANDATE_MAX_EQUITY")
        reject_reasons.append(
            f"Equity {metrics['equity_weight']:.4f} exceeds max_equity {mandate.max_equity:.4f}."
        )

    if metrics["portfolio_duration"] > mandate.max_fi_duration + 1e-5:
        reject_rules.append("MANDATE_MAX_FI_DURATION")
        reject_reasons.append(
            f"Duration {metrics['portfolio_duration']:.4f}y exceeds "
            f"max_fi_duration {mandate.max_fi_duration:.4f}y."
        )

    if metrics["max_single_weight"] > mandate.max_single + 1e-5:
        reject_rules.append("MANDATE_MAX_SINGLE")
        reject_reasons.append(
            f"Single-asset max {metrics['max_single_weight']:.4f} exceeds "
            f"max_single {mandate.max_single:.4f}."
        )

    if not mandate.allow_hy and metrics["hy_weight"] > 1e-7:
        reject_rules.append("MANDATE_NO_HY")
        reject_reasons.append(
            f"HY_CREDIT weight {metrics['hy_weight']:.4f} forbidden when allow_hy=False."
        )

    if mandate.esg_only and metrics["non_esg_weight"] > 1e-7:
        reject_rules.append("MANDATE_ESG_ONLY")
        reject_reasons.append(
            f"Non-ESG weight {metrics['non_esg_weight']:.4f} forbidden when esg_only=True."
        )

    restricted_breach = [
        t for t in mandate.restricted_tickers if float(proposed_weights.get(t, 0.0)) > 1e-7
    ]
    if restricted_breach:
        reject_rules.append("MANDATE_RESTRICTED_TICKER")
        reject_reasons.append(f"Restricted client tickers allocated: {restricted_breach}")

    effective_cash_w = (
        float(post_trade_cash_weight)
        if post_trade_cash_weight is not None
        else metrics["cash_weight"]
    )
    if effective_cash_w < mandate.min_cash - 1e-5:
        reject_rules.append("MANDATE_MIN_CASH")
        reject_reasons.append(
            f"Cash weight {effective_cash_w:.4f} below min_cash {mandate.min_cash:.4f}."
        )

    # 4. FINRA Rule 2111 Quantitative Suitability (Anti-Churning & Deadband)
    if current_weights:
        l1_drift = sum(
            abs(float(proposed_weights.get(c, 0.0)) - float(current_weights.get(c, 0.0)))
            for c in ASSET_CODES
        )
    else:
        l1_drift = 0.0

    one_way_turnover = 0.5 * l1_drift
    projected_turnover = float(annualized_turnover) + one_way_turnover
    projected_cost_ratio = float(cumulative_cost_ratio) + float(projected_trade_cost_ratio)

    if projected_turnover >= FINRA_MAX_ANNUAL_TURNOVER:
        reject_rules.append("FINRA_TURNOVER_CEILING")
        reject_reasons.append(
            f"Projected annual turnover {projected_turnover:.4f}x >= "
            f"{FINRA_MAX_ANNUAL_TURNOVER:.1f}x."
        )

    if projected_cost_ratio >= FINRA_MAX_COST_TO_EQUITY:
        reject_rules.append("FINRA_COST_TO_EQUITY")
        reject_reasons.append(
            f"Projected cost-to-equity {projected_cost_ratio:.4f} >= "
            f"{FINRA_MAX_COST_TO_EQUITY:.2f}."
        )

    active_breach = has_active_mandate_breach(mandate, current_weights)
    if current_weights and 1e-6 < l1_drift < FINRA_MIN_DRIFT_DEADBAND and not active_breach:
        reject_rules.append("FINRA_DRIFT_DEADBAND")
        reject_reasons.append(
            f"Immaterial rebalance drift {l1_drift:.4f} < {FINRA_MIN_DRIFT_DEADBAND:.3f} "
            "with no active mandate breach."
        )

    # 5. Post-trade individual order consistency
    if proposed_orders is not None:
        for order in proposed_orders:
            order_spec = ASSET_BY_CODE.get(order.asset_code)
            if order_spec is None:
                reject_rules.append("POST_TRADE_INVALID_ORDER_ASSET")
                reject_reasons.append(f"Order asset unknown: {order.asset_code}")
            if order.quantity <= 0.0 or order.notional <= 0.0 or order.fee_total < 0.0:
                reject_rules.append("POST_TRADE_INVALID_ORDER_SIZE")
                reject_reasons.append(
                    f"Invalid order quantities/fees on {order.asset_code}: qty={order.quantity}"
                )
            if order.side == "BUY" and order.asset_code in mandate.restricted_tickers:
                reject_rules.append("POST_TRADE_RESTRICTED_BUY")
                reject_reasons.append(f"BUY order targets restricted ticker {order.asset_code}.")
            if order.side == "BUY" and not mandate.allow_hy and order_spec and order_spec.is_hy:
                reject_rules.append("POST_TRADE_HY_BUY")
                reject_reasons.append("BUY order targets HY_CREDIT when allow_hy=False.")
            if (
                order.side == "BUY"
                and mandate.esg_only
                and order_spec
                and not order_spec.esg_eligible
            ):
                reject_rules.append("POST_TRADE_NON_ESG_BUY")
                reject_reasons.append(
                    f"BUY order targets non-ESG asset {order.asset_code} when esg_only=True."
                )

    measured = {
        **metrics,
        "effective_cash_weight": effective_cash_w,
        "l1_drift": l1_drift,
        "projected_annualized_turnover": projected_turnover,
        "projected_cost_ratio": projected_cost_ratio,
        "current_drawdown": float(current_drawdown),
    }
    limits = {
        "max_equity": mandate.max_equity,
        "min_cash": mandate.min_cash,
        "max_single": mandate.max_single,
        "max_fi_duration": mandate.max_fi_duration,
        "allow_hy": mandate.allow_hy,
        "esg_only": mandate.esg_only,
        "max_drawdown": mandate.max_drawdown,
        "max_annual_turnover": FINRA_MAX_ANNUAL_TURNOVER,
        "max_cost_to_equity": FINRA_MAX_COST_TO_EQUITY,
        "min_drift_deadband": FINRA_MIN_DRIFT_DEADBAND,
    }

    if reject_rules:
        return ComplianceVerdict(
            status=ComplianceStatus.REJECT,
            rule_ids=sorted(set(reject_rules)),
            measured=measured,
            limits=limits,
            policy_version=POLICY_VERSION,
            reason="; ".join(reject_reasons),
        )

    # 6. Drawdown Circuit Breaker -> HITL escalation unless strictly defensive de-risking
    if current_drawdown >= mandate.max_drawdown:
        cur_eq = (
            _extract_portfolio_metrics(current_weights)["equity_weight"]
            if current_weights
            else 1.0
        )
        safe_core = (
            float(proposed_weights.get("TBILL_CASH", 0.0))
            + float(proposed_weights.get("GSEC", 0.0))
            + float(proposed_weights.get("GREEN_BOND", 0.0))
        )
        is_strictly_derisking = (
            metrics["equity_weight"] <= min(cur_eq, mandate.max_equity * 0.5) + 1e-6
            and safe_core >= max(0.75, 1.0 - mandate.max_equity * 0.5) - 1e-6
        )
        if not is_strictly_derisking or current_drawdown >= mandate.max_drawdown + 0.02:
            return ComplianceVerdict(
                status=ComplianceStatus.ESCALATE_HITL,
                rule_ids=["CB_DRAWDOWN_ESCALATION"],
                measured=measured,
                limits=limits,
                policy_version=POLICY_VERSION,
                reason=(
                    f"Drawdown {current_drawdown:.4f} breached max_drawdown "
                    f"{mandate.max_drawdown:.4f}; advisor HITL sign-off required."
                ),
            )

    return ComplianceVerdict(
        status=ComplianceStatus.PASS,
        rule_ids=["SEBI_PRE_ADVICE", "MANDATE_BOUNDS", "FINRA_2111_SUITABILITY"],
        measured=measured,
        limits=limits,
        policy_version=POLICY_VERSION,
        reason="All pre-trade and post-trade suitability checks passed.",
    )


async def persist_compliance_decision(
    session: AsyncSession,
    *,
    portfolio_id: int,
    cycle_id: int | None,
    verdict: ComplianceVerdict,
) -> ComplianceDecision:
    """Persist a deterministic compliance verdict row to PostgreSQL."""
    row = ComplianceDecision(
        cycle_id=cycle_id,
        portfolio_id=portfolio_id,
        verdict=verdict.status.value,
        rule_ids=verdict.rule_ids,
        measured=verdict.measured,
        limits=verdict.limits,
        policy_version=verdict.policy_version,
        reason=verdict.reason,
    )
    session.add(row)
    await session.flush()
    return row
