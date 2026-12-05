import {
  ArrowRight,
  Cpu,
  Database,
  FileSpreadsheet,
  GitBranch,
  ShieldCheck,
  Users,
} from "lucide-react";
import type { OverviewResponse } from "../types/api";
import { formatCurrencyCompact, formatSourceLabel } from "../utils/format";
import { Tooltip } from "./Tooltip";
import type { ActiveTab } from "./HeaderNav";

interface HomeViewProps {
  overview: OverviewResponse | null;
  onNavigate: (tab: ActiveTab) => void;
}

const PIPELINE_NODES = [
  "macro_regime",
  "drift_monitor",
  "optimizer",
  "compliance_gate",
  "remediation / hitl",
  "execution",
  "audit_summary",
] as const;

export function HomeView({ overview, onNavigate }: HomeViewProps) {
  const capabilities: {
    title: string;
    desc: string;
    meta: string;
    tab: ActiveTab;
    icon: typeof Cpu;
  }[] = [
    {
      title: "Fleet Overview & Benchmarks",
      desc: "Inspect total AUM across 5 client suitability archetypes, active market horizon, and normalized SPY vs 60/40 benchmark telemetry.",
      meta: overview
        ? `${formatCurrencyCompact(overview.fleet_nav)} across ${overview.total_accounts} accounts`
        : "Real-time fleet telemetry",
      tab: "overview",
      icon: Database,
    },
    {
      title: "Client Portfolios & Onboarding",
      desc: "Inspect Decimal position weights, SEBI/FINRA mandate ceilings, recent orders, and onboard custom client portfolios into PostgreSQL.",
      meta: "Search, filter, weight bars & live onboarding",
      tab: "portfolios",
      icon: Users,
    },
    {
      title: "Real ETFs, CSV Upload & SSE Runs",
      desc: "Run live multi-cycle simulations over real 2024–2026 Yahoo Finance ETF proxies, uploaded custom CSVs, or synthetic stress shocks.",
      meta: overview ? `Active feed: ${formatSourceLabel(overview.market_source)}` : "Multi-source ingestion",
      tab: "governance",
      icon: FileSpreadsheet,
    },
    {
      title: "HITL Approvals & SHA-256 Audit",
      desc: "Trigger or resolve paused LangGraph human-in-the-loop checkpoints, filter compliance gate verdicts, and verify tamper-evident hash chains.",
      meta: overview
        ? `${overview.intact_chains}/${overview.total_chains} intact chains · ${overview.compliance_breaches} breaches`
        : "Zero-breach cryptographic auditability",
      tab: "governance",
      icon: ShieldCheck,
    },
  ];

  return (
    <div className="space-y-8 py-2">
      <section className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-6 sm:p-10">
        <div className="max-w-3xl space-y-4">
          <div className="inline-flex items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--surface-subtle)] px-3 py-1 text-[11px] text-[var(--text-muted)]">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
            <span>Autonomous Portfolio Management System</span>
          </div>

          <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">
            Autonomous multi-agent portfolio governance with deterministic financial invariants.
          </h1>

          <p className="text-sm leading-relaxed text-[var(--text-muted)]">
            APMS orchestrates vectorized SciPy SLSQP portfolio optimization inside a 9-node
            LangGraph workflow backed by PostgreSQL 18. Every rebalance validates SEBI IA and FINRA
            Rule 2111 suitability constraints pre-trade, settles via zero-sum double-entry ledger
            postings, and seals immutable SHA-256 audit chains per client account.
          </p>

          <div className="flex flex-wrap items-center gap-2.5 pt-2">
            <Tooltip
              position="bottom"
              align="left"
              text="View fleet AUM, settled orders, benchmark curves, and suitability tier breakdowns"
            >
              <button
                type="button"
                onClick={() => onNavigate("overview")}
                className="inline-flex items-center gap-2 rounded-lg bg-[var(--accent-bg)] px-4 py-2 text-xs font-medium text-[var(--accent-fg)] transition hover:opacity-90"
              >
                <span>Open Fleet Overview</span>
                <ArrowRight className="h-3.5 w-3.5" />
              </button>
            </Tooltip>
            <Tooltip
              position="bottom"
              text="Inspect 50+ portfolios, position weights, mandate bounds, or onboard a new client"
            >
              <button
                type="button"
                onClick={() => onNavigate("portfolios")}
                className="inline-flex items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] px-4 py-2 text-xs font-medium transition hover:border-[var(--text-muted)]"
              >
                <span>Explore Portfolios & Onboard</span>
              </button>
            </Tooltip>
            <Tooltip
              position="bottom"
              text="Test HITL pause/resume interrupts, upload CSV prices, stream simulations, and audit SHA-256 chains"
            >
              <button
                type="button"
                onClick={() => onNavigate("governance")}
                className="inline-flex items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] px-4 py-2 text-xs font-medium transition hover:border-[var(--text-muted)]"
              >
                <span>HITL, Audit & Run Simulation</span>
              </button>
            </Tooltip>
          </div>
        </div>
      </section>

      <section className="grid grid-cols-1 gap-4 md:grid-cols-2">
        {capabilities.map((item) => {
          const Icon = item.icon;
          return (
            <button
              key={item.title}
              type="button"
              onClick={() => onNavigate(item.tab)}
              className="group rounded-xl border border-[var(--border)] bg-[var(--surface)] p-5 text-left transition hover:border-[var(--text-muted)]"
            >
              <div className="flex items-start justify-between gap-3">
                <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)]">
                  <Icon className="h-4 w-4" />
                </div>
                <ArrowRight className="h-4 w-4 text-[var(--text-muted)] transition group-hover:translate-x-0.5 group-hover:text-[var(--text-primary)]" />
              </div>
              <h2 className="mt-4 text-sm font-semibold">{item.title}</h2>
              <p className="mt-1.5 text-xs leading-relaxed text-[var(--text-muted)]">{item.desc}</p>
              <div className="mt-3 text-[11px] font-medium text-[var(--text-primary)] tabular-nums">
                {item.meta}
              </div>
            </button>
          );
        })}
      </section>

      <section className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-5">
        <div className="mb-3 flex items-center gap-2 text-xs font-semibold">
          <GitBranch className="h-3.5 w-3.5 text-[var(--text-muted)]" />
          <span>9-Node LangGraph Execution Control Plane</span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {PIPELINE_NODES.map((node, idx) => (
            <div key={node} className="flex items-center gap-2">
              <span className="rounded-md border border-[var(--border)] bg-[var(--surface-subtle)] px-2.5 py-1 font-mono text-[11px]">
                {node}
              </span>
              {idx < PIPELINE_NODES.length - 1 && (
                <span className="text-xs text-[var(--text-muted)]">→</span>
              )}
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
