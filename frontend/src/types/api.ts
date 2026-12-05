export type ArchetypeCode =
  | "CONSERVATIVE"
  | "MODERATE"
  | "GROWTH"
  | "AGGRESSIVE"
  | "ESG_INSTITUTIONAL";

export type MarketSource = "synthetic" | "yfinance" | "csv";

export interface ReadyResponse {
  status: "ready" | "degraded";
  database: string;
  graph_compiled: boolean;
  strict_msgpack: boolean;
  portfolios_count: number;
}

export interface BenchmarkPoint {
  day: number;
  trade_date: string;
  spy_norm: number;
  balanced_norm: number;
}

export interface OverviewArchetypeItem {
  archetype: string;
  accounts: number;
  total_nav: number;
  max_dd: number;
}

export interface OverviewResponse {
  fleet_nav: number;
  total_accounts: number;
  orders_count: number;
  compliance_breaches: number;
  unbalanced_tx: number;
  intact_chains: number;
  total_chains: number;
  pending_approvals_count: number;
  market_source: string;
  trading_days: number;
  archetypes: OverviewArchetypeItem[];
  benchmark_series: BenchmarkPoint[];
}

export interface PortfolioSummary {
  id: number;
  external_code: string;
  name: string;
  archetype: string;
  nav: number;
  peak_nav: number;
  current_drawdown: number;
  annualized_turnover: number;
  cumulative_cost_ratio: number;
  status: string;
}

export interface ArchetypeAggregate {
  archetype: string;
  accounts: number;
  total_nav: number;
  mean_drawdown: number;
}

export interface PortfolioListResponse {
  total_accounts: number;
  fleet_nav: number;
  archetypes: ArchetypeAggregate[];
  portfolios: PortfolioSummary[];
}

export interface HoldingItem {
  asset_code: string;
  quantity: number;
  avg_cost_basis: number;
  market_price: number;
  market_value: number;
  current_weight: number;
}

export interface PortfolioHoldingsResponse {
  portfolio: PortfolioSummary;
  cash_balance: number;
  holdings: HoldingItem[];
}

export interface RiskProfileSnapshot {
  version: number;
  risk_aversion: number;
  max_equity: number;
  min_cash: number;
  max_single: number;
  allow_hy: boolean;
  esg_only: boolean;
  max_fi_duration: number;
  max_drawdown: number;
  assessed_at: string;
  expires_at: string;
}

export interface ComplianceDecisionItem {
  id: number;
  cycle_id: number | null;
  verdict: string;
  rule_ids: string[];
  policy_version: string;
  reason: string;
  created_at: string;
}

export interface OrderSummaryItem {
  id: number;
  cycle_id: number;
  asset_code: string;
  side: string;
  quantity: number;
  filled_price: number;
  notional: number;
  slippage_fee: number;
  brokerage_fee: number;
  idempotency_key: string;
  status: string;
  created_at: string;
}

export interface PortfolioMetricsResponse {
  portfolio: PortfolioSummary;
  restricted_tickers: string[];
  risk_profile: RiskProfileSnapshot | null;
  recent_decisions: ComplianceDecisionItem[];
  recent_orders: OrderSummaryItem[];
}

export interface PendingApprovalItem {
  thread_id: string;
  external_code: string;
  portfolio_id: number;
  run_id: string;
  cycle_idx: number;
  rule_ids: string[];
  reason: string;
  order_count: number;
  target_weights: Record<string, number>;
}

export interface PendingApprovalsResponse {
  pending_count: number;
  approvals: PendingApprovalItem[];
}

export interface ApprovalResumeResponse {
  thread_id: string;
  approved: boolean;
  reviewer: string;
  execution_status: string;
  executed_order_keys: string[];
}

export interface AuditFailureItem {
  seq_no: number;
  failure_type: string;
  detail: string;
}

export interface AuditEventItem {
  seq_no: number;
  event_type: string;
  actor: string;
  created_at_iso: string;
  payload_sha256: string;
  prev_hash: string;
  event_hash: string;
  payload_json: string;
}

export interface AuditVerifyResponse {
  account_chain_key: string;
  event_count: intOrNumber;
  intact: boolean;
  head_hash: string | null;
  failures: AuditFailureItem[];
  recent_events: AuditEventItem[];
  metadata: Record<string, unknown>;
}

type intOrNumber = number;

export interface FleetComplianceDecisionItem {
  id: number;
  external_code: string;
  verdict: string;
  rule_ids: string[];
  policy_version: string;
  reason: string;
  created_at: string;
}

export interface ComplianceLogResponse {
  decisions: FleetComplianceDecisionItem[];
}

export interface ClientOnboardRequest {
  external_code: string;
  name: string;
  archetype: ArchetypeCode;
  initial_aum: number;
  restricted_tickers: string[];
  max_equity?: number;
  min_cash?: number;
  max_single?: number;
  esg_only?: boolean;
}

export interface ClientOnboardResponse {
  portfolio: PortfolioSummary;
  risk_profile: RiskProfileSnapshot;
  cash_balance: number;
}

export interface MarketCsvUploadResponse {
  csv_path: string;
  trading_days: number;
  assets_loaded: string[];
  start_date: string;
  end_date: string;
}

export interface SimulationRunRequest {
  accounts: number;
  days: number;
  seed: number;
  mode: "deterministic" | "hybrid";
  market_source: MarketSource;
  csv_path?: string | null;
  inject_shocks: boolean;
  auto_resolve_hitl: boolean;
  stream: boolean;
}

export interface SimulationRunResponse {
  run_id: string;
  accounts: number;
  trading_days: number;
  active_cycles: number;
  llm_mode: string;
  llm_calls: number;
  total_elapsed_s: number;
  avg_cycle_ms: number;
  orders_settled: number;
  hitl_interrupts: number;
  fallbacks_triggered: number;
  compliance_breaches: number;
  unbalanced_tx: number;
  broken_audit_chains: number;
  total_audit_events: number;
  fleet_initial_aum: number;
  fleet_final_aum: number;
  mean_cagr: number;
  mean_sharpe: number;
  mean_sortino: number;
  worst_max_drawdown: number;
  mean_annualized_turnover: number;
  drained_early: boolean;
  archetype_metrics: Record<string, Record<string, number>>;
}

export interface SseCycleEvent {
  run_id: string;
  cycle_idx: number;
  total_cycles: number;
  trading_day: number;
  trigger_type: string;
  macro_regime: string;
  cycle_ms: number;
  orders_settled: number;
}
