import { useMemo, useState } from "react";
import type { BenchmarkPoint, OverviewResponse } from "../types/api";
import { formatCurrencyCompact, formatPct, formatSourceLabel } from "../utils/format";
import { Tooltip } from "./Tooltip";

interface OverviewViewProps {
  overview: OverviewResponse | null;
  loading: boolean;
  onJumpToGovernance: () => void;
}

function BenchmarkChart({ series }: { series: BenchmarkPoint[] }) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  const geometry = useMemo(() => {
    if (series.length < 2) return null;
    const width = 680;
    const height = 220;
    const padX = 36;
    const padY = 20;

    const allVals = series.flatMap((p) => [p.spy_norm, p.balanced_norm]);
    const minVal = Math.min(...allVals) * 0.985;
    const maxVal = Math.max(...allVals) * 1.015;
    const rangeY = Math.max(1e-6, maxVal - minVal);

    const toX = (idx: number) =>
      padX + (idx / (series.length - 1)) * (width - padX * 2);
    const toY = (val: number) =>
      height - padY - ((val - minVal) / rangeY) * (height - padY * 2);

    const spyPath = series
      .map((p, i) => `${i === 0 ? "M" : "L"} ${toX(i).toFixed(1)} ${toY(p.spy_norm).toFixed(1)}`)
      .join(" ");
    const balPath = series
      .map((p, i) => `${i === 0 ? "M" : "L"} ${toX(i).toFixed(1)} ${toY(p.balanced_norm).toFixed(1)}`)
      .join(" ");

    const ticks = [0, 0.5, 1].map((frac) => ({
      val: minVal + frac * rangeY,
      y: toY(minVal + frac * rangeY),
    }));

    return { width, height, padX, padY, spyPath, balPath, toX, toY, ticks };
  }, [series]);

  if (!geometry) {
    return (
      <div className="flex h-56 items-center justify-center text-xs text-[var(--text-muted)]">
        Run a simulation to populate market benchmark telemetry.
      </div>
    );
  }

  const activeIdx = hoverIdx !== null ? hoverIdx : series.length - 1;
  const activePoint = series[activeIdx];

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-4">
          <span className="inline-flex items-center gap-1.5 text-[var(--text-primary)]">
            <span className="h-2 w-2 rounded-full bg-emerald-500" />
            SPY Equity Index: <strong className="tabular-nums">{activePoint.spy_norm.toFixed(1)}</strong>
          </span>
          <span className="inline-flex items-center gap-1.5 text-[var(--text-muted)]">
            <span className="h-2 w-2 rounded-full bg-zinc-400" />
            60/40 Benchmark:{" "}
            <strong className="tabular-nums text-[var(--text-primary)]">
              {activePoint.balanced_norm.toFixed(1)}
            </strong>
          </span>
        </div>
        <span className="tabular-nums text-[var(--text-muted)]">
          Day {activePoint.day} · {activePoint.trade_date}
        </span>
      </div>

      <svg
        viewBox={`0 0 ${geometry.width} ${geometry.height}`}
        className="h-56 w-full select-none"
        onMouseLeave={() => setHoverIdx(null)}
      >
        {geometry.ticks.map((t, i) => (
          <g key={i}>
            <line
              x1={geometry.padX}
              x2={geometry.width - geometry.padX}
              y1={t.y}
              y2={t.y}
              stroke="var(--chart-grid)"
              strokeDasharray="3 3"
            />
            <text
              x={geometry.padX - 6}
              y={t.y + 3}
              textAnchor="end"
              fontSize="10"
              fill="var(--text-muted)"
              className="tabular-nums"
            >
              {t.val.toFixed(0)}
            </text>
          </g>
        ))}

        <path
          d={geometry.balPath}
          fill="none"
          stroke="var(--text-muted)"
          strokeWidth="1.6"
          strokeDasharray="4 3"
        />
        <path d={geometry.spyPath} fill="none" stroke="#10b981" strokeWidth="2.2" />

        {hoverIdx !== null && (
          <line
            x1={geometry.toX(activeIdx)}
            x2={geometry.toX(activeIdx)}
            y1={geometry.padY}
            y2={geometry.height - geometry.padY}
            stroke="var(--border)"
          />
        )}

        <circle
          cx={geometry.toX(activeIdx)}
          cy={geometry.toY(activePoint.spy_norm)}
          r="3.5"
          fill="#10b981"
        />
        <circle
          cx={geometry.toX(activeIdx)}
          cy={geometry.toY(activePoint.balanced_norm)}
          r="3"
          fill="var(--text-muted)"
        />

        {series.map((_, idx) => {
          const sliceW = (geometry.width - geometry.padX * 2) / series.length;
          return (
            <rect
              key={idx}
              x={geometry.toX(idx) - sliceW / 2}
              y={0}
              width={Math.max(4, sliceW)}
              height={geometry.height}
              fill="transparent"
              onMouseEnter={() => setHoverIdx(idx)}
            />
          );
        })}
      </svg>
    </div>
  );
}

export function OverviewView({ overview, loading, onJumpToGovernance }: OverviewViewProps) {
  if (loading && !overview) {
    return (
      <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-8 text-center text-sm text-[var(--text-muted)]">
        Loading fleet telemetry...
      </div>
    );
  }
  if (!overview) return null;

  const healthyLedger = overview.compliance_breaches === 0 && overview.unbalanced_tx === 0;
  const chainsOk = overview.intact_chains === overview.total_chains && overview.total_chains > 0;
  const maxArchNav = Math.max(1, ...overview.archetypes.map((a) => a.total_nav));

  return (
    <div className="space-y-6">
      <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-5">
          <div className="text-xs font-medium text-[var(--text-muted)]">Total Fleet NAV</div>
          <div className="mt-2 text-2xl font-semibold tracking-tight tabular-nums">
            {formatCurrencyCompact(overview.fleet_nav)}
          </div>
          <div className="mt-1 text-xs text-[var(--text-muted)] tabular-nums">
            {overview.total_accounts} active portfolios · {overview.trading_days} market days
          </div>
        </div>

        <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-5">
          <div className="text-xs font-medium text-[var(--text-muted)]">Orders Settled</div>
          <div className="mt-2 text-2xl font-semibold tracking-tight tabular-nums">
            {overview.orders_count.toLocaleString("en-US")}
          </div>
          <div className="mt-1 text-xs text-[var(--text-muted)]">
            Feed: {formatSourceLabel(overview.market_source)}
          </div>
        </div>

        <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-5">
          <div className="flex items-center justify-between text-xs font-medium text-[var(--text-muted)]">
            <span>Mandate & Ledger Parity</span>
            <span
              className={`h-2 w-2 rounded-full ${healthyLedger ? "bg-emerald-500" : "bg-rose-500"}`}
            />
          </div>
          <div className="mt-2 text-2xl font-semibold tracking-tight tabular-nums">
            {overview.compliance_breaches} / {overview.unbalanced_tx}
          </div>
          <div className="mt-1 text-xs text-[var(--text-muted)]">
            Breaches / Unbalanced PG18 Tx
          </div>
        </div>

        <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-5">
          <div className="flex items-center justify-between text-xs font-medium text-[var(--text-muted)]">
            <span>SHA-256 Audit Chains</span>
            <span className={`h-2 w-2 rounded-full ${chainsOk ? "bg-emerald-500" : "bg-amber-400"}`} />
          </div>
          <div className="mt-2 text-2xl font-semibold tracking-tight tabular-nums">
            {overview.intact_chains} / {overview.total_chains}
          </div>
          <div className="mt-1 flex items-center justify-between text-xs text-[var(--text-muted)]">
            <span>Intact hash chains</span>
            {overview.pending_approvals_count > 0 && (
              <Tooltip
                align="right"
                text="Open Governance tab to review paused LangGraph checkpoints requiring human sign-off"
              >
                <button
                  type="button"
                  onClick={onJumpToGovernance}
                  className="font-medium text-amber-500 hover:underline"
                >
                  {overview.pending_approvals_count} HITL waiting
                </button>
              </Tooltip>
            )}
          </div>
        </div>
      </section>

      <section className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-5 lg:col-span-7">
          <div className="mb-4 flex items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold tracking-tight">
                Market Regime & Benchmark Curve
              </h2>
              <p className="text-xs text-[var(--text-muted)]">
                Normalized base-100 performance across seeded horizon
              </p>
            </div>
          </div>
          <BenchmarkChart series={overview.benchmark_series} />
        </div>

        <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-5 lg:col-span-5">
          <div className="mb-4">
            <h2 className="text-sm font-semibold tracking-tight">
              Suitability Archetype Allocation
            </h2>
            <p className="text-xs text-[var(--text-muted)]">
              Fleet capital & worst observed drawdown per mandate tier
            </p>
          </div>
          <div className="space-y-3.5">
            {overview.archetypes.map((arch) => {
              const barPct = Math.max(4, (arch.total_nav / maxArchNav) * 100);
              return (
                <div key={arch.archetype} className="space-y-1">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-medium">
                      {arch.archetype.replace("_", " ")}{" "}
                      <span className="text-[var(--text-muted)]">({arch.accounts})</span>
                    </span>
                    <span className="tabular-nums text-[var(--text-muted)]">
                      <strong className="text-[var(--text-primary)]">
                        {formatCurrencyCompact(arch.total_nav)}
                      </strong>{" "}
                      · DD {formatPct(arch.max_dd)}
                    </span>
                  </div>
                  <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-subtle)]">
                    <div
                      className="h-full rounded-full bg-[var(--accent-bg)] transition-all"
                      style={{ width: `${barPct}%` }}
                    />
                  </div>
                </div>
              );
            })}
            {overview.archetypes.length === 0 && (
              <p className="text-xs text-[var(--text-muted)]">No portfolios seeded yet.</p>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}
