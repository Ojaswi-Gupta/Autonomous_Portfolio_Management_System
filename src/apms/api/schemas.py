"""Pydantic v2 request and response schemas for the APMS REST and SSE API."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: Literal["ok"]
    strict_msgpack: bool
    llm_mode: str
    version: str


class ReadyResponse(BaseModel):
    status: Literal["ready", "degraded"]
    database: str
    graph_compiled: bool
    strict_msgpack: bool
    portfolios_count: int


class PortfolioSummary(BaseModel):
    id: int
    external_code: str
    name: str
    archetype: str
    nav: float
    peak_nav: float
    current_drawdown: float
    annualized_turnover: float
    cumulative_cost_ratio: float
    status: str


class ArchetypeAggregate(BaseModel):
    archetype: str
    accounts: int
    total_nav: float
    mean_drawdown: float


class PortfolioListResponse(BaseModel):
    total_accounts: int
    fleet_nav: float
    archetypes: list[ArchetypeAggregate]
    portfolios: list[PortfolioSummary]


class HoldingItem(BaseModel):
    asset_code: str
    quantity: float
    avg_cost_basis: float
    market_price: float
    market_value: float
    current_weight: float


class PortfolioHoldingsResponse(BaseModel):
    portfolio: PortfolioSummary
    cash_balance: float
    holdings: list[HoldingItem]


class RiskProfileSnapshot(BaseModel):
    version: int
    risk_aversion: float
    max_equity: float
    min_cash: float
    max_single: float
    allow_hy: bool
    esg_only: bool
    max_fi_duration: float
    max_drawdown: float
    assessed_at: datetime
    expires_at: datetime


class ComplianceDecisionItem(BaseModel):
    id: int
    cycle_id: int | None
    verdict: str
    rule_ids: list[str]
    policy_version: str
    reason: str
    created_at: datetime


class OrderSummaryItem(BaseModel):
    id: int
    cycle_id: int
    asset_code: str
    side: str
    quantity: float
    filled_price: float
    notional: float
    slippage_fee: float
    brokerage_fee: float
    idempotency_key: str
    status: str
    created_at: datetime


class PortfolioMetricsResponse(BaseModel):
    portfolio: PortfolioSummary
    restricted_tickers: list[str]
    risk_profile: RiskProfileSnapshot | None
    recent_decisions: list[ComplianceDecisionItem]
    recent_orders: list[OrderSummaryItem]


class SimulationRunRequest(BaseModel):
    accounts: int = Field(default=50, ge=1, le=500)
    days: int = Field(default=504, ge=21, le=1008)
    seed: int = Field(default=42)
    mode: Literal["deterministic", "hybrid"] = Field(default="deterministic")
    market_source: Literal["synthetic", "yfinance", "csv"] = Field(default="synthetic")
    csv_path: str | None = Field(default=None)
    inject_shocks: bool = Field(default=True)
    auto_resolve_hitl: bool = Field(default=True)
    stream: bool = Field(default=False)


class SimulationRunResponse(BaseModel):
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


class PendingApprovalItem(BaseModel):
    thread_id: str
    external_code: str
    portfolio_id: int
    run_id: str
    cycle_idx: int
    rule_ids: list[str]
    reason: str
    order_count: int
    target_weights: dict[str, float]


class PendingApprovalsResponse(BaseModel):
    pending_count: int
    approvals: list[PendingApprovalItem]


class ApprovalResumeRequest(BaseModel):
    approved: bool
    reviewer: str = Field(default="operator", min_length=1, max_length=64)
    notes: str = Field(default="", max_length=280)


class ApprovalResumeResponse(BaseModel):
    thread_id: str
    approved: bool
    reviewer: str
    execution_status: str
    executed_order_keys: list[str]


class AuditFailureItem(BaseModel):
    seq_no: int
    failure_type: str
    detail: str


class AuditEventItem(BaseModel):
    seq_no: int
    event_type: str
    actor: str
    created_at_iso: str
    payload_sha256: str
    prev_hash: str
    event_hash: str
    payload_json: str


class AuditVerifyResponse(BaseModel):
    account_chain_key: str
    event_count: int
    intact: bool
    head_hash: str | None
    failures: list[AuditFailureItem]
    recent_events: list[AuditEventItem]
    metadata: dict[str, Any] = Field(default_factory=dict)
