import { Activity, Moon, RefreshCw, ShieldCheck, Sun } from "lucide-react";
import { formatSourceLabel } from "../utils/format";
import { Tooltip } from "./Tooltip";

export type ActiveTab = "home" | "overview" | "portfolios" | "governance";

interface HeaderNavProps {
  activeTab: ActiveTab;
  onSelectTab: (tab: ActiveTab) => void;
  isDark: boolean;
  onToggleTheme: () => void;
  readyStatus: "ready" | "degraded" | "loading";
  marketSource: string;
  pendingCount: number;
  refreshing: boolean;
  lastSyncedAt: string | null;
  onRefresh: () => void;
}

export function HeaderNav({
  activeTab,
  onSelectTab,
  isDark,
  onToggleTheme,
  readyStatus,
  marketSource,
  pendingCount,
  refreshing,
  lastSyncedAt,
  onRefresh,
}: HeaderNavProps) {
  const tabs: { id: ActiveTab; label: string; badge?: number }[] = [
    { id: "home", label: "Home" },
    { id: "overview", label: "Overview" },
    { id: "portfolios", label: "Portfolios" },
    {
      id: "governance",
      label: "Governance & Run",
      badge: pendingCount > 0 ? pendingCount : undefined,
    },
  ];

  return (
    <header className="sticky top-0 z-30 border-b border-[var(--border)] bg-[var(--surface)]/90 backdrop-blur">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
        <div className="flex items-center gap-3">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)]">
            <Activity className="h-4 w-4" />
          </div>
          <div>
            <div className="flex items-center gap-2 text-sm font-semibold tracking-tight">
              <span>APMS</span>
              <span className="font-normal text-[var(--text-muted)]">Console</span>
            </div>
            <div className="flex items-center gap-2 text-[11px] text-[var(--text-muted)]">
              <span className="inline-flex items-center gap-1">
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    readyStatus === "ready"
                      ? "bg-emerald-500"
                      : readyStatus === "degraded"
                        ? "bg-rose-500"
                        : "bg-amber-400"
                  }`}
                />
                {readyStatus === "ready"
                  ? "PG18 Ready"
                  : readyStatus === "degraded"
                    ? "Degraded"
                    : "Connecting"}
              </span>
              <span>·</span>
              <span>{formatSourceLabel(marketSource)}</span>
            </div>
          </div>
        </div>

        <nav className="flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] p-1">
          {tabs.map((tab) => {
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => onSelectTab(tab.id)}
                className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition ${
                  active
                    ? "bg-[var(--accent-bg)] text-[var(--accent-fg)] shadow-xs"
                    : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                }`}
              >
                <span>{tab.label}</span>
                {tab.badge !== undefined && (
                  <span
                    className={`rounded-full px-1.5 py-0.5 text-[10px] font-semibold tabular-nums ${
                      active
                        ? "bg-amber-400/20 text-amber-300"
                        : "bg-amber-500/15 text-amber-500"
                    }`}
                  >
                    {tab.badge}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        <div className="flex items-center gap-2">
          <Tooltip
            position="bottom"
            align="right"
            text={
              lastSyncedAt
                ? `Last synced ${lastSyncedAt} · Re-fetch KPIs, portfolios & HITL queue`
                : "Re-fetch KPIs, portfolios & HITL queue from PG18"
            }
          >
            <button
              type="button"
              onClick={onRefresh}
              aria-label="Refresh dashboard telemetry"
              className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-[var(--border)] bg-[var(--surface-subtle)] text-[var(--text-muted)] transition hover:text-[var(--text-primary)]"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
            </button>
          </Tooltip>
          <Tooltip
            position="bottom"
            align="right"
            text="Open interactive Swagger OpenAPI UI in a new tab to inspect schemas and call REST endpoints directly"
          >
            <a
              href="/docs"
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border)] bg-[var(--surface-subtle)] px-2.5 py-1.5 text-xs text-[var(--text-muted)] transition hover:text-[var(--text-primary)]"
            >
              <ShieldCheck className="h-3.5 w-3.5" />
              <span>API Docs</span>
            </a>
          </Tooltip>
          <Tooltip
            position="bottom"
            align="right"
            text={
              isDark
                ? "Switch to Paper light minimalist theme"
                : "Switch to Obsidian dark minimalist theme"
            }
          >
            <button
              type="button"
              onClick={onToggleTheme}
              aria-label="Toggle color theme"
              className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-[var(--border)] bg-[var(--surface-subtle)] text-[var(--text-muted)] transition hover:text-[var(--text-primary)]"
            >
              {isDark ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
            </button>
          </Tooltip>
        </div>
      </div>
    </header>
  );
}
