import { Plus, Search, Sparkles, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client";
import type {
  ArchetypeCode,
  ClientOnboardRequest,
  PortfolioHoldingsResponse,
  PortfolioMetricsResponse,
  PortfolioSummary,
} from "../types/api";
import {
  ALL_ASSETS,
  ARCHETYPE_DEFAULTS,
  ARCHETYPE_LABELS,
  formatCurrencyFull,
  formatPct,
} from "../utils/format";
import type { ToastTone } from "./ToastBanner";
import { Tooltip } from "./Tooltip";

interface PortfoliosViewProps {
  portfolios: PortfolioSummary[];
  onClientOnboarded: (newPortfolioId: number) => Promise<void>;
  onNotify: (tone: ToastTone, title: string, detail?: string) => void;
}

export function PortfoliosView({
  portfolios,
  onClientOnboarded,
  onNotify,
}: PortfoliosViewProps) {
  const [search, setSearch] = useState("");
  const [archetypeFilter, setArchetypeFilter] = useState<string>("ALL");
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [highlightedId, setHighlightedId] = useState<number | null>(null);
  const rowRefs = useRef<Record<number, HTMLButtonElement | null>>({});
  const [holdingsData, setHoldingsData] = useState<PortfolioHoldingsResponse | null>(null);
  const [metricsData, setMetricsData] = useState<PortfolioMetricsResponse | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [archetype, setArchetype] = useState<ArchetypeCode>("MODERATE");
  const [aum, setAum] = useState("1500000");
  const [restricted, setRestricted] = useState<string[]>([]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return portfolios.filter((p) => {
      const archOk = archetypeFilter === "ALL" || p.archetype === archetypeFilter;
      const qOk =
        !q ||
        p.external_code.toLowerCase().includes(q) ||
        p.name.toLowerCase().includes(q);
      return archOk && qOk;
    });
  }, [portfolios, search, archetypeFilter]);

  useEffect(() => {
    if (filtered.length > 0 && (selectedId === null || !filtered.some((p) => p.id === selectedId))) {
      setSelectedId(filtered[0].id);
    }
  }, [filtered, selectedId]);

  useEffect(() => {
    if (selectedId === null) return;
    let active = true;
    setDetailLoading(true);
    setDetailError(null);
    Promise.all([api.getHoldings(selectedId), api.getMetrics(selectedId)])
      .then(([h, m]) => {
        if (!active) return;
        setHoldingsData(h);
        setMetricsData(m);
      })
      .catch((err) => {
        if (active) {
          setDetailError(err instanceof Error ? err.message : "Failed to load portfolio details");
        }
      })
      .finally(() => {
        if (active) setDetailLoading(false);
      });
    return () => {
      active = false;
    };
  }, [selectedId]);

  const fillDemoClient = () => {
    let idx = 1;
    while (portfolios.some((p) => p.external_code === `ACCT_DEMO_${String(idx).padStart(2, "0")}`)) {
      idx += 1;
    }
    setCode(`ACCT_DEMO_${String(idx).padStart(2, "0")}`);
    setName("Apex Sovereign Trust");
    setArchetype("MODERATE");
    setAum("2000000");
    setRestricted(["GOLD"]);
    setFormError(null);
  };

  useEffect(() => {
    if (!drawerOpen) return;
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") setDrawerOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [drawerOpen]);

  useEffect(() => {
    if (highlightedId === null) return;
    const el = rowRefs.current[highlightedId];
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
    const timer = window.setTimeout(() => setHighlightedId(null), 15000);
    return () => window.clearTimeout(timer);
  }, [highlightedId, portfolios]);

  const toggleTicker = (ticker: string) => {
    setRestricted((prev) =>
      prev.includes(ticker) ? prev.filter((t) => t !== ticker) : [...prev, ticker],
    );
  };

  const handleOnboardSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);
    const trimmedCode = code.trim().toUpperCase();
    const trimmedName = name.trim();
    if (!/^[A-Za-z0-9_-]{3,32}$/.test(trimmedCode)) {
      setFormError(
        "Account Code must be 3–32 characters using only letters, numbers, underscores, or hyphens.",
      );
      return;
    }
    if (trimmedName.length < 2) {
      setFormError("Client Name must be at least 2 characters.");
      return;
    }
    const parsedAum = Number(aum);
    if (!Number.isFinite(parsedAum) || parsedAum <= 0) {
      setFormError("Initial AUM must be greater than zero.");
      return;
    }
    const payload: ClientOnboardRequest = {
      external_code: trimmedCode,
      name: trimmedName,
      archetype,
      initial_aum: parsedAum,
      restricted_tickers: restricted,
    };
    setSubmitting(true);
    try {
      const created = await api.onboardClient(payload);
      setDrawerOpen(false);
      setCode("");
      setName("");
      setRestricted([]);
      setSearch("");
      setArchetypeFilter("ALL");
      await onClientOnboarded(created.portfolio.id);
      setSelectedId(created.portfolio.id);
      setHighlightedId(created.portfolio.id);
      onNotify(
        "success",
        `Client ${created.portfolio.external_code} onboarded`,
        `${created.portfolio.name} funded with ${formatCurrencyFull(created.cash_balance)} + SHA-256 genesis event.`,
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to onboard client";
      setFormError(msg);
      onNotify("error", "Client onboarding failed", msg);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search className="pointer-events-none absolute top-2.5 left-2.5 h-3.5 w-3.5 text-[var(--text-muted)]" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Filter accounts..."
              className="w-52 rounded-lg border border-[var(--border)] bg-[var(--surface)] py-1.5 pr-3 pl-8 text-xs focus:outline-none"
            />
          </div>
          <select
            value={archetypeFilter}
            onChange={(e) => setArchetypeFilter(e.target.value)}
            className="rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1.5 text-xs focus:outline-none"
          >
            <option value="ALL">All Archetypes ({portfolios.length})</option>
            {ARCHETYPE_LABELS.map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </select>
        </div>

        <Tooltip
          align="right"
          position="bottom"
          text="Create a new client portfolio funded via PG18 double-entry ledger with a SHA-256 genesis audit event"
        >
          <button
            type="button"
            onClick={() => setDrawerOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--accent-bg)] px-3 py-1.5 text-xs font-medium text-[var(--accent-fg)] transition hover:opacity-90"
          >
            <Plus className="h-3.5 w-3.5" />
            <span>Onboard Client</span>
          </button>
        </Tooltip>
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] lg:col-span-5">
          <div className="max-h-[580px] overflow-y-auto divide-y divide-[var(--border)]">
            {filtered.map((p) => {
              const selected = p.id === selectedId;
              const isNew = p.id === highlightedId;
              return (
                <button
                  key={p.id}
                  ref={(el) => {
                    rowRefs.current[p.id] = el;
                  }}
                  type="button"
                  onClick={() => setSelectedId(p.id)}
                  className={`flex w-full items-center justify-between px-4 py-3 text-left transition ${
                    isNew
                      ? "bg-emerald-500/10 ring-1 ring-inset ring-emerald-500/60"
                      : selected
                        ? "bg-[var(--surface-subtle)]"
                        : "hover:bg-[var(--surface-subtle)]/60"
                  }`}
                >
                  <div>
                    <div className="flex items-center gap-2 text-xs font-semibold">
                      <span className="font-mono">{p.external_code}</span>
                      {isNew && (
                        <span className="rounded bg-emerald-500/20 px-1.5 py-0.5 text-[9px] font-bold tracking-wide text-emerald-500">
                          NEW
                        </span>
                      )}
                      <span className="rounded border border-[var(--border)] px-1.5 py-0.5 text-[10px] font-normal text-[var(--text-muted)]">
                        {p.archetype}
                      </span>
                    </div>
                    <div className="mt-0.5 text-xs text-[var(--text-muted)]">{p.name}</div>
                  </div>
                  <div className="text-right tabular-nums">
                    <div className="text-xs font-semibold">{formatCurrencyFull(p.nav)}</div>
                    <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                      DD {formatPct(p.current_drawdown)} · {p.annualized_turnover.toFixed(2)}x
                    </div>
                  </div>
                </button>
              );
            })}
            {filtered.length === 0 && (
              <div className="space-y-2 p-6 text-center text-xs text-[var(--text-muted)]">
                <div>No portfolios match your filter.</div>
                {(search || archetypeFilter !== "ALL") && (
                  <button
                    type="button"
                    onClick={() => {
                      setSearch("");
                      setArchetypeFilter("ALL");
                    }}
                    className="font-medium text-[var(--text-primary)] underline"
                  >
                    Clear filters
                  </button>
                )}
              </div>
            )}
          </div>
        </div>

        <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-5 lg:col-span-7">
          {detailError && (
            <div className="mb-3 rounded-lg border border-rose-500/40 bg-rose-500/10 p-2.5 text-xs text-rose-400">
              {detailError}
            </div>
          )}
          {detailLoading && !holdingsData ? (
            <div className="py-12 text-center text-xs text-[var(--text-muted)]">
              Loading portfolio details...
            </div>
          ) : holdingsData && metricsData ? (
            <div className="space-y-5">
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--border)] pb-4">
                <div>
                  <div className="flex items-center gap-2">
                    <h2 className="font-mono text-base font-semibold">
                      {holdingsData.portfolio.external_code}
                    </h2>
                    {holdingsData.portfolio.id === highlightedId && (
                      <span className="rounded bg-emerald-500/20 px-2 py-0.5 text-[10px] font-semibold text-emerald-500">
                        NEWLY ONBOARDED
                      </span>
                    )}
                    <span className="rounded-md border border-[var(--border)] bg-[var(--surface-subtle)] px-2 py-0.5 text-[11px] text-[var(--text-muted)]">
                      {holdingsData.portfolio.archetype}
                    </span>
                  </div>
                  <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                    {holdingsData.portfolio.name}
                  </p>
                </div>
                <div className="flex gap-6 text-right tabular-nums">
                  <div>
                    <div className="text-[11px] text-[var(--text-muted)]">Portfolio NAV</div>
                    <div className="text-sm font-semibold">
                      {formatCurrencyFull(holdingsData.portfolio.nav)}
                    </div>
                  </div>
                  <div>
                    <div className="text-[11px] text-[var(--text-muted)]">Cash Ledger</div>
                    <div className="text-sm font-semibold">
                      {formatCurrencyFull(holdingsData.cash_balance)}
                    </div>
                  </div>
                </div>
              </div>

              {metricsData.risk_profile && (
                <div className="space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--text-muted)]">
                    <span>
                      Mandate{" "}
                      <strong className="text-[var(--text-primary)]">
                        v{metricsData.risk_profile.version}
                      </strong>
                    </span>
                    <span className="tabular-nums">
                      SEBI Window:{" "}
                      {metricsData.risk_profile.assessed_at.slice(0, 10)} →{" "}
                      {metricsData.risk_profile.expires_at.slice(0, 10)}
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
                    {[
                      ["Max Equity", formatPct(metricsData.risk_profile.max_equity, 0)],
                      ["Min Cash", formatPct(metricsData.risk_profile.min_cash, 0)],
                      ["Max Single", formatPct(metricsData.risk_profile.max_single, 0)],
                      ["Max Drawdown", formatPct(metricsData.risk_profile.max_drawdown, 0)],
                      ["Max FI Dur", `${metricsData.risk_profile.max_fi_duration.toFixed(1)}y`],
                      [
                        "ESG / HY",
                        `${metricsData.risk_profile.esg_only ? "ESG Only" : "All"} · ${
                          metricsData.risk_profile.allow_hy ? "HY+" : "No HY"
                        }`,
                      ],
                    ].map(([label, val]) => (
                      <div
                        key={label}
                        className="rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] px-3 py-2"
                      >
                        <div className="text-[10px] text-[var(--text-muted)]">{label}</div>
                        <div className="mt-0.5 text-xs font-semibold tabular-nums">{val}</div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              <div>
                <div className="mb-2.5 flex items-center justify-between text-xs">
                  <span className="font-semibold">Position Weights</span>
                  {metricsData.restricted_tickers.length > 0 && (
                    <span className="text-[11px] text-amber-500">
                      Restricted: {metricsData.restricted_tickers.join(", ")}
                    </span>
                  )}
                </div>
                {holdingsData.holdings.length === 0 ? (
                  <p className="rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] p-4 text-xs text-[var(--text-muted)]">
                    100% funded in cash ledger. Run a simulation cycle to allocate across assets.
                  </p>
                ) : (
                  <div className="space-y-2">
                    {holdingsData.holdings.map((h) => {
                      const pct = Math.min(100, Math.max(1, h.current_weight * 100));
                      return (
                        <div key={h.asset_code} className="space-y-1 text-xs">
                          <div className="flex items-center justify-between tabular-nums">
                            <span className="font-mono font-medium">{h.asset_code}</span>
                            <span className="text-[var(--text-muted)]">
                              {h.quantity.toFixed(2)} sh ·{" "}
                              <strong className="text-[var(--text-primary)]">
                                {formatCurrencyFull(h.market_value)}
                              </strong>{" "}
                              ({formatPct(h.current_weight)})
                            </span>
                          </div>
                          <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-subtle)]">
                            <div
                              className="h-full rounded-full bg-[var(--accent-bg)]"
                              style={{ width: `${pct}%` }}
                            />
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              <div className="grid grid-cols-1 gap-4 border-t border-[var(--border)] pt-4 md:grid-cols-2">
                <div>
                  <div className="mb-2 text-xs font-semibold">Recent Settled Orders</div>
                  <div className="max-h-40 overflow-y-auto">
                    {metricsData.recent_orders.length === 0 ? (
                      <p className="text-xs text-[var(--text-muted)]">No executed orders yet.</p>
                    ) : (
                      <table className="w-full text-left text-xs tabular-nums">
                        <thead>
                          <tr className="border-b border-[var(--border)] text-[11px] text-[var(--text-muted)]">
                            <th className="py-1.5">Asset</th>
                            <th className="py-1.5">Side</th>
                            <th className="py-1.5 text-right">Notional</th>
                            <th className="py-1.5 text-right">Status</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[var(--border)]">
                          {metricsData.recent_orders.slice(0, 8).map((o) => (
                            <tr key={o.id}>
                              <td className="py-1.5 font-mono">{o.asset_code}</td>
                              <td className="py-1.5">{o.side}</td>
                              <td className="py-1.5 text-right">
                                {formatCurrencyFull(o.notional)}
                              </td>
                              <td className="py-1.5 text-right text-emerald-500">{o.status}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    )}
                  </div>
                </div>

                <div>
                  <div className="mb-2 text-xs font-semibold">Portfolio Compliance Checks</div>
                  <div className="max-h-40 overflow-y-auto divide-y divide-[var(--border)]">
                    {metricsData.recent_decisions.length === 0 ? (
                      <p className="text-xs text-[var(--text-muted)]">No gate checks recorded yet.</p>
                    ) : (
                      metricsData.recent_decisions.slice(0, 8).map((d) => (
                        <div key={d.id} className="flex items-start justify-between gap-2 py-1.5 text-xs">
                          <div>
                            <div className="font-mono text-[11px]">
                              {d.rule_ids.join(", ") || "MANDATE_OK"}
                            </div>
                            <div className="text-[11px] text-[var(--text-muted)]">
                              {d.reason.slice(0, 70)}
                            </div>
                          </div>
                          <span
                            className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                              d.verdict === "PASS"
                                ? "bg-emerald-500/15 text-emerald-500"
                                : d.verdict === "REJECT"
                                  ? "bg-rose-500/15 text-rose-400"
                                  : "bg-amber-500/15 text-amber-500"
                            }`}
                          >
                            {d.verdict}
                          </span>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              </div>
            </div>
          ) : (
            <div className="py-12 text-center text-xs text-[var(--text-muted)]">
              Select a portfolio to inspect mandate bounds and holdings.
            </div>
          )}
        </div>
      </div>

      {drawerOpen && (
        <div
          onClick={() => setDrawerOpen(false)}
          className="fixed inset-0 z-50 flex justify-end bg-black/50 backdrop-blur-xs"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="h-full w-full max-w-md overflow-y-auto border-l border-[var(--border)] bg-[var(--surface)] p-6 shadow-2xl"
          >
            <div className="mb-5 flex items-center justify-between border-b border-[var(--border)] pb-3">
              <div>
                <h3 className="text-sm font-semibold">Onboard Client Mandate</h3>
                <p className="text-xs text-[var(--text-muted)]">
                  Creates PostgreSQL ledger + SHA-256 genesis event
                </p>
              </div>
              <div className="flex items-center gap-1.5">
                <Tooltip
                  position="bottom"
                  align="right"
                  text="Auto-fill a valid sample client mandate and unused account code for testing"
                >
                  <button
                    type="button"
                    onClick={fillDemoClient}
                    className="inline-flex items-center gap-1 rounded-md border border-[var(--border)] bg-[var(--surface-subtle)] px-2 py-1 text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                  >
                    <Sparkles className="h-3 w-3" />
                    <span>Fill Example</span>
                  </button>
                </Tooltip>
                <button
                  type="button"
                  onClick={() => setDrawerOpen(false)}
                  className="rounded-md p-1 text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>

            <form onSubmit={handleOnboardSubmit} className="space-y-4 text-xs">
              <div>
                <label className="mb-1 block font-medium">Account Code</label>
                <input
                  required
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                  placeholder="e.g. ACCT_INST_01 (3–32 chars)"
                  className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] px-3 py-2 font-mono focus:outline-none"
                />
              </div>

              <div>
                <label className="mb-1 block font-medium">Client Name</label>
                <input
                  required
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="e.g. Horizon Treasury Trust"
                  className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] px-3 py-2 focus:outline-none"
                />
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="mb-1 block font-medium">Archetype</label>
                  <select
                    value={archetype}
                    onChange={(e) => setArchetype(e.target.value as ArchetypeCode)}
                    className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] px-2.5 py-2 focus:outline-none"
                  >
                    {ARCHETYPE_LABELS.map((a) => (
                      <option key={a} value={a}>
                        {a}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="mb-1 block font-medium">Initial AUM (USD)</label>
                  <input
                    required
                    type="number"
                    min="1000"
                    step="1000"
                    value={aum}
                    onChange={(e) => setAum(e.target.value)}
                    className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] px-3 py-2 tabular-nums focus:outline-none"
                  />
                </div>
              </div>

              <div className="rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] p-3">
                <div className="mb-1.5 text-[10px] font-semibold uppercase tracking-wide text-[var(--text-muted)]">
                  Inherited {archetype} Mandate Defaults
                </div>
                <div className="grid grid-cols-3 gap-2 text-[11px] tabular-nums">
                  <span>Max Equity: {ARCHETYPE_DEFAULTS[archetype].maxEquity}</span>
                  <span>Min Cash: {ARCHETYPE_DEFAULTS[archetype].minCash}</span>
                  <span>Max Single: {ARCHETYPE_DEFAULTS[archetype].maxSingle}</span>
                  <span>Max DD: {ARCHETYPE_DEFAULTS[archetype].maxDrawdown}</span>
                  <span>Max Dur: {ARCHETYPE_DEFAULTS[archetype].maxFiDuration}</span>
                  <span>
                    {ARCHETYPE_DEFAULTS[archetype].esgLabel} ·{" "}
                    {ARCHETYPE_DEFAULTS[archetype].hyLabel}
                  </span>
                </div>
              </div>

              <div>
                <label className="mb-1.5 block font-medium">Restricted Assets (Optional)</label>
                <div className="grid grid-cols-3 gap-1.5">
                  {ALL_ASSETS.map((ticker) => {
                    const checked = restricted.includes(ticker);
                    return (
                      <button
                        key={ticker}
                        type="button"
                        onClick={() => toggleTicker(ticker)}
                        className={`rounded-md border px-2 py-1 text-left font-mono text-[10px] transition ${
                          checked
                            ? "border-amber-500/60 bg-amber-500/15 text-amber-500"
                            : "border-[var(--border)] bg-[var(--surface-subtle)] text-[var(--text-muted)]"
                        }`}
                      >
                        {ticker}
                      </button>
                    );
                  })}
                </div>
              </div>

              {formError && (
                <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-2.5 text-rose-400">
                  {formError}
                </div>
              )}

              <button
                type="submit"
                disabled={submitting}
                className="w-full rounded-lg bg-[var(--accent-bg)] py-2.5 font-semibold text-[var(--accent-fg)] transition hover:opacity-90 disabled:opacity-50"
              >
                {submitting ? "Onboarding..." : "Create Client Portfolio"}
              </button>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
