import { Check, Copy, Play, ShieldAlert, Sparkles, Upload, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, streamSimulation } from "../api/client";
import type {
  AuditVerifyResponse,
  FleetComplianceDecisionItem,
  MarketSource,
  PendingApprovalItem,
  SimulationRunResponse,
  SseCycleEvent,
} from "../types/api";
import { ALL_ASSETS, formatPct } from "../utils/format";
import type { ToastTone } from "./ToastBanner";
import { Tooltip } from "./Tooltip";

function buildSampleMarketCsv(days: number = 25): string {
  const basePrices: Record<string, number> = {
    GSEC: 100,
    AAA_BOND: 105,
    AA_BOND: 82,
    HY_CREDIT: 78,
    LARGE_CAP: 480,
    MID_CAP: 280,
    INTL_EQ: 50,
    GOLD: 210,
    REIT_INVIT: 88,
    TBILL_CASH: 110,
    ESG_EQ: 115,
    GREEN_BOND: 48,
  };
  const header = ["trade_date", ...ALL_ASSETS].join(",");
  const rows: string[] = [header];
  const startMs = Date.UTC(2025, 0, 2);
  let offset = 0;
  for (let d = 0; d < days; d += 1) {
    let dt = new Date(startMs + offset * 86_400_000);
    while (dt.getUTCDay() === 0 || dt.getUTCDay() === 6) {
      offset += 1;
      dt = new Date(startMs + offset * 86_400_000);
    }
    const iso = dt.toISOString().slice(0, 10);
    const vals = ALL_ASSETS.map((code, idx) => {
      const wave = 1 + 0.0012 * d + 0.004 * Math.sin(d * 0.4 + idx);
      return (basePrices[code] * wave).toFixed(2);
    });
    rows.push([iso, ...vals].join(","));
    offset += 1;
  }
  return rows.join("\n");
}

interface GovernanceViewProps {
  accountCodes: string[];
  onStateMutated: () => Promise<void>;
  onNotify: (tone: ToastTone, title: string, detail?: string) => void;
}

export function GovernanceView({ accountCodes, onStateMutated, onNotify }: GovernanceViewProps) {
  const [approvals, setApprovals] = useState<PendingApprovalItem[]>([]);
  const [demoAccount, setDemoAccount] = useState<string>(accountCodes[0] ?? "ACCT_0001");
  const [hitlBanner, setHitlBanner] = useState<string | null>(null);
  const [hitlError, setHitlError] = useState<string | null>(null);
  const [reviewerNote, setReviewerNote] = useState("");
  const [hitlBusy, setHitlBusy] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const [verdictFilter, setVerdictFilter] = useState<string>("ALL");
  const [decisions, setDecisions] = useState<FleetComplianceDecisionItem[]>([]);

  const [auditAccount, setAuditAccount] = useState<string>(accountCodes[0] ?? "ACCT_0001");
  const [auditResult, setAuditResult] = useState<AuditVerifyResponse | null>(null);
  const [auditError, setAuditError] = useState<string | null>(null);

  const [simSource, setSimSource] = useState<MarketSource>("yfinance");
  const [simAccounts, setSimAccounts] = useState<number>(5);
  const [simDays, setSimDays] = useState<number>(42);
  const [autoResolveHitl, setAutoResolveHitl] = useState<boolean>(true);
  const [uploadedCsvPath, setUploadedCsvPath] = useState<string | null>(null);
  const [uploadedCsvMeta, setUploadedCsvMeta] = useState<string | null>(null);
  const [sseRunning, setSseRunning] = useState(false);
  const [cycleProgress, setCycleProgress] = useState<SseCycleEvent | null>(null);
  const [simResult, setSimResult] = useState<SimulationRunResponse | null>(null);
  const [simError, setSimError] = useState<string | null>(null);

  const loadApprovals = useCallback(async () => {
    const res = await api.listPendingApprovals();
    setApprovals(res.approvals);
  }, []);

  const loadDecisions = useCallback(async (verdict: string) => {
    const res = await api.listComplianceDecisions(verdict, 40);
    setDecisions(res.decisions);
  }, []);

  const loadAudit = useCallback(
    async (acct: string, notifyUser: boolean = false) => {
      setAuditError(null);
      try {
        const res = await api.verifyAuditChain(acct);
        setAuditResult(res);
        if (notifyUser) {
          onNotify(
            res.intact ? "success" : "error",
            `${res.account_chain_key} audit ${res.intact ? "INTACT" : "TAMPERED"}`,
            `${res.event_count} SHA-256 chain events verified (head ${res.head_hash?.slice(0, 12) ?? "N/A"}).`,
          );
        }
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Audit check failed";
        setAuditResult(null);
        setAuditError(msg);
        if (notifyUser) onNotify("error", "Audit verification failed", msg);
      }
    },
    [onNotify],
  );

  const handleCopy = async (key: string, value: string) => {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey(null), 1500);
    } catch {
      // clipboard unavailable
    }
  };

  useEffect(() => {
    loadApprovals();
    loadDecisions(verdictFilter);
    if (auditAccount) loadAudit(auditAccount);
  }, [loadApprovals, loadDecisions, loadAudit, verdictFilter, auditAccount]);

  useEffect(() => {
    if (accountCodes.length > 0) {
      if (!accountCodes.includes(auditAccount)) setAuditAccount(accountCodes[0]);
      if (!accountCodes.includes(demoAccount)) setDemoAccount(accountCodes[0]);
    }
  }, [accountCodes, auditAccount, demoAccount]);

  const handleTriggerDemoHitl = async () => {
    setHitlBusy("demo");
    setHitlBanner(null);
    setHitlError(null);
    try {
      const created = await api.triggerDemoInterrupt(demoAccount);
      setHitlBanner(`Created HITL checkpoint ${created.thread_id} for ${created.external_code}.`);
      onNotify(
        "info",
        `Demo HITL created for ${created.external_code}`,
        `Checkpoint ${created.thread_id} paused — click Approve or Reject below.`,
      );
      await loadApprovals();
      await onStateMutated();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to trigger HITL interrupt";
      setHitlError(msg);
      onNotify("error", "Demo interrupt failed", msg);
    } finally {
      setHitlBusy(null);
    }
  };

  const handleResume = async (threadId: string, approved: boolean) => {
    setHitlBusy(threadId);
    setHitlBanner(null);
    setHitlError(null);
    try {
      const res = await api.resumeApproval(threadId, approved, "operator", reviewerNote);
      setReviewerNote("");
      const summaryText = `Resolved ${res.thread_id} (approved=${String(res.approved)}, status=${res.execution_status}, orders=${res.executed_order_keys.length}).`;
      setHitlBanner(summaryText);
      onNotify(
        res.approved ? "success" : "info",
        res.approved ? "HITL Checkpoint Approved" : "HITL Checkpoint Rejected",
        `${res.execution_status} · ${res.executed_order_keys.length} order(s) processed.`,
      );
      await Promise.all([loadApprovals(), loadDecisions(verdictFilter), onStateMutated()]);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to resume HITL checkpoint";
      setHitlError(msg);
      onNotify("error", "HITL resume failed", msg);
    } finally {
      setHitlBusy(null);
    }
  };

  const handleLoadSampleCsv = async () => {
    setSimError(null);
    try {
      const uploaded = await api.uploadMarketCsv(buildSampleMarketCsv(25), "sample_25d_prices.csv");
      setUploadedCsvPath(uploaded.csv_path);
      setUploadedCsvMeta(
        `${uploaded.trading_days} days (${uploaded.start_date} to ${uploaded.end_date})`,
      );
      setSimSource("csv");
      setSimDays(uploaded.trading_days);
      onNotify(
        "success",
        "Sample CSV dataset loaded",
        `${uploaded.trading_days} days (${uploaded.start_date} → ${uploaded.end_date}) ready to run.`,
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to load sample CSV";
      setSimError(msg);
      onNotify("error", "Sample CSV load failed", msg);
    }
  };

  const handleCsvFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setSimError(null);
    try {
      const content = await file.text();
      const uploaded = await api.uploadMarketCsv(content, file.name);
      setUploadedCsvPath(uploaded.csv_path);
      setUploadedCsvMeta(
        `${uploaded.trading_days} days (${uploaded.start_date} to ${uploaded.end_date})`,
      );
      setSimSource("csv");
      setSimDays(Math.min(504, Math.max(21, uploaded.trading_days)));
      onNotify(
        "success",
        `Uploaded ${file.name}`,
        `${uploaded.trading_days} trading days (${uploaded.start_date} → ${uploaded.end_date}) validated.`,
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : "CSV upload failed";
      setSimError(msg);
      onNotify("error", "CSV upload failed", msg);
    }
  };

  const handleRunSse = async () => {
    setSimError(null);
    setSimResult(null);
    setCycleProgress(null);
    if (simSource === "csv" && !uploadedCsvPath) {
      setSimError("Upload a custom CSV file first.");
      return;
    }
    setSseRunning(true);
    try {
      await streamSimulation(
        {
          accounts: simAccounts,
          days: simDays,
          seed: 42,
          mode: "deterministic",
          market_source: simSource,
          csv_path: simSource === "csv" ? uploadedCsvPath : null,
          inject_shocks: simSource === "synthetic",
          auto_resolve_hitl: autoResolveHitl,
          stream: true,
        },
        {
          onCycle: (evt) => setCycleProgress(evt),
          onComplete: async (summary) => {
            setSimResult(summary);
            onNotify(
              "success",
              `Simulation complete (${summary.total_elapsed_s}s)`,
              `${summary.orders_settled} orders · CAGR ${formatPct(summary.mean_cagr)} · ${summary.compliance_breaches} breaches.`,
            );
            await Promise.all([loadApprovals(), loadDecisions(verdictFilter), onStateMutated()]);
          },
          onError: (detail) => {
            setSimError(detail);
            onNotify("error", "Simulation stream error", detail);
          },
        },
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Simulation stream failed";
      setSimError(msg);
      onNotify("error", "Simulation failed", msg);
    } finally {
      setSseRunning(false);
    }
  };

  return (
    <div className="space-y-6">
      <section className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-5 lg:col-span-6">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold">Interactive HITL Approval Queue</h2>
              <p className="text-xs text-[var(--text-muted)]">
                PostgreSQL-checkpointed LangGraph interrupts requiring human approval
              </p>
            </div>
            <div className="flex items-center gap-2">
              <select
                value={demoAccount}
                onChange={(e) => setDemoAccount(e.target.value)}
                className="rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] px-2 py-1.5 font-mono text-xs focus:outline-none"
              >
                {(accountCodes.length > 0 ? accountCodes : ["ACCT_0001"]).map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
              <Tooltip
                align="right"
                text="Create a real PG18-checkpointed LangGraph drawdown interrupt for the selected client"
              >
                <button
                  type="button"
                  onClick={handleTriggerDemoHitl}
                  disabled={hitlBusy !== null}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--accent-bg)] px-3 py-1.5 text-xs font-medium text-[var(--accent-fg)] transition hover:opacity-90 disabled:opacity-50"
                >
                  <ShieldAlert className="h-3.5 w-3.5" />
                  <span>{hitlBusy === "demo" ? "Creating..." : "Trigger Demo Interrupt"}</span>
                </button>
              </Tooltip>
            </div>
          </div>

          {hitlError && (
            <div className="mb-3 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-400">
              {hitlError}
            </div>
          )}

          {hitlBanner && (
            <div className="mb-3 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 font-mono text-[11px] text-emerald-400">
              {hitlBanner}
            </div>
          )}

          {approvals.length === 0 ? (
            <div className="rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] p-5 text-center text-xs text-[var(--text-muted)]">
              No pending HITL interrupts. Trigger a demo drawdown interrupt above to test pause/resume.
            </div>
          ) : (
            <div className="space-y-3">
              <input
                type="text"
                value={reviewerNote}
                onChange={(e) => setReviewerNote(e.target.value)}
                placeholder="Optional reviewer note recorded in audit log..."
                className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] px-3 py-1.5 text-xs focus:outline-none"
              />
              {approvals.map((a) => (
                <div
                  key={a.thread_id}
                  className="space-y-2.5 rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] p-3.5 text-xs"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <span className="font-mono font-semibold">{a.external_code}</span>
                      <span className="ml-2 text-[var(--text-muted)]">
                        Cycle {a.cycle_idx} · {a.order_count} orders
                      </span>
                      <div className="mt-0.5 flex items-center gap-1.5 font-mono text-[10px] text-[var(--text-muted)]">
                        <span>{a.thread_id}</span>
                        <button
                          type="button"
                          onClick={() => handleCopy(a.thread_id, a.thread_id)}
                          aria-label="Copy thread ID"
                          className="rounded p-0.5 hover:text-[var(--text-primary)]"
                        >
                          {copiedKey === a.thread_id ? (
                            <Check className="h-3 w-3 text-emerald-500" />
                          ) : (
                            <Copy className="h-3 w-3" />
                          )}
                        </button>
                      </div>
                    </div>
                    <span className="rounded border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-[10px] font-medium text-amber-500">
                      {a.rule_ids.join(", ") || "HITL_ESCALATION"}
                    </span>
                  </div>
                  <p className="text-[var(--text-muted)]">{a.reason}</p>
                  <div className="flex flex-wrap gap-1.5">
                    {Object.entries(a.target_weights)
                      .filter(([, w]) => w >= 0.02)
                      .map(([k, w]) => (
                        <span
                          key={k}
                          className="rounded border border-[var(--border)] bg-[var(--surface)] px-1.5 py-0.5 font-mono text-[10px]"
                        >
                          {k}: {formatPct(w, 1)}
                        </span>
                      ))}
                  </div>
                  <div className="flex gap-2 pt-1">
                    <Tooltip
                      align="left"
                      text="Resume this paused LangGraph checkpoint and atomically settle proposed orders"
                    >
                      <button
                        type="button"
                        disabled={hitlBusy !== null}
                        onClick={() => handleResume(a.thread_id, true)}
                        className="inline-flex items-center gap-1 rounded-md bg-emerald-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
                      >
                        <Check className="h-3 w-3" />
                        Approve
                      </button>
                    </Tooltip>
                    <Tooltip text="Decline proposed orders and route checkpoint cleanly to safe hold/fallback">
                      <button
                        type="button"
                        disabled={hitlBusy !== null}
                        onClick={() => handleResume(a.thread_id, false)}
                        className="inline-flex items-center gap-1 rounded-md border border-rose-500/40 bg-rose-500/10 px-2.5 py-1 text-[11px] font-medium text-rose-400 hover:bg-rose-500/20 disabled:opacity-50"
                      >
                        <X className="h-3 w-3" />
                        Reject
                      </button>
                    </Tooltip>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-5 lg:col-span-6">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold">Live SSE Simulation & Custom CSV</h2>
              <p className="text-xs text-[var(--text-muted)]">
                Stream real-data or uploaded CSV portfolios through LangGraph cycles
              </p>
            </div>
          </div>

          <div className="space-y-3 text-xs">
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
              <div>
                <label className="mb-1 block text-[11px] text-[var(--text-muted)]">
                  Market Dataset
                </label>
                <select
                  value={simSource}
                  onChange={(e) => setSimSource(e.target.value as MarketSource)}
                  className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] px-2.5 py-1.5 focus:outline-none"
                >
                  <option value="yfinance">Real ETFs (yfinance)</option>
                  <option value="synthetic">Synthetic + Shocks</option>
                  <option value="csv">Uploaded CSV</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[11px] text-[var(--text-muted)]">Accounts</label>
                <input
                  type="number"
                  min={1}
                  max={500}
                  value={simAccounts}
                  onChange={(e) => setSimAccounts(Math.min(500, Math.max(1, Number(e.target.value))))}
                  className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] px-2.5 py-1.5 tabular-nums focus:outline-none"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] text-[var(--text-muted)]">Days</label>
                <input
                  type="number"
                  min={21}
                  max={504}
                  value={simDays}
                  onChange={(e) => setSimDays(Math.max(21, Number(e.target.value)))}
                  className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] px-2.5 py-1.5 tabular-nums focus:outline-none"
                />
              </div>
            </div>

            <label className="inline-flex cursor-pointer items-center gap-2 text-[11px] text-[var(--text-muted)]">
              <input
                type="checkbox"
                checked={autoResolveHitl}
                onChange={(e) => setAutoResolveHitl(e.target.checked)}
                className="rounded border-[var(--border)]"
              />
              <span>Auto-resolve simulated HITL interrupts (uncheck to pause cycles in queue)</span>
            </label>

            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-dashed border-[var(--border)] bg-[var(--surface-subtle)] p-3">
              <div className="flex flex-wrap items-center gap-3">
                <Tooltip
                  align="left"
                  text="Upload a custom wide or long CSV of daily asset closes to simulate out-of-sample data"
                >
                  <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)]">
                    <Upload className="h-3.5 w-3.5" />
                    <span>
                      {uploadedCsvMeta
                        ? `Loaded CSV: ${uploadedCsvMeta}`
                        : "Upload custom price CSV..."}
                    </span>
                    <input type="file" accept=".csv" onChange={handleCsvFile} className="hidden" />
                  </label>
                </Tooltip>
                <Tooltip text="Generate and upload a ready-to-run 25-day 12-asset CSV sample via /upload-csv">
                  <button
                    type="button"
                    onClick={handleLoadSampleCsv}
                    className="inline-flex items-center gap-1 rounded border border-[var(--border)] bg-[var(--surface)] px-2 py-1 text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                  >
                    <Sparkles className="h-3 w-3" />
                    <span>Load Sample CSV</span>
                  </button>
                </Tooltip>
              </div>

              <Tooltip
                align="right"
                text="Execute active rebalance cycles across the selected accounts and stream live SSE progress"
              >
                <button
                  type="button"
                  disabled={sseRunning}
                  onClick={handleRunSse}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--accent-bg)] px-3 py-1.5 font-medium text-[var(--accent-fg)] transition hover:opacity-90 disabled:opacity-50"
                >
                  <Play className="h-3 w-3" />
                  <span>{sseRunning ? "Streaming..." : "Run Stream"}</span>
                </button>
              </Tooltip>
            </div>

            {cycleProgress && (
              <div className="space-y-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] p-3 tabular-nums">
                <div className="flex justify-between">
                  <span>
                    Cycle {cycleProgress.cycle_idx}/{cycleProgress.total_cycles} (Day{" "}
                    {cycleProgress.trading_day})
                  </span>
                  <span className="text-[var(--text-muted)]">
                    {cycleProgress.macro_regime} · {cycleProgress.cycle_ms.toFixed(0)}ms
                  </span>
                </div>
                <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface)]">
                  <div
                    className="h-full rounded-full bg-emerald-500 transition-all"
                    style={{
                      width: `${Math.round((cycleProgress.cycle_idx / Math.max(1, cycleProgress.total_cycles)) * 100)}%`,
                    }}
                  />
                </div>
              </div>
            )}

            {simResult && (
              <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3 text-emerald-400 tabular-nums">
                Completed in {simResult.total_elapsed_s}s · {simResult.orders_settled} orders · CAGR{" "}
                {formatPct(simResult.mean_cagr)} · Breaches {simResult.compliance_breaches} ·
                Unbalanced {simResult.unbalanced_tx}
              </div>
            )}

            {simError && (
              <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-2.5 text-rose-400">
                {simError}
              </div>
            )}
          </div>
        </div>
      </section>

      <section className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-5 lg:col-span-7">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-semibold">Compliance Gate Log</h2>
            <select
              value={verdictFilter}
              onChange={(e) => setVerdictFilter(e.target.value)}
              className="rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] px-2.5 py-1 text-xs focus:outline-none"
            >
              <option value="ALL">All Verdicts</option>
              <option value="PASS">PASS Only</option>
              <option value="REJECT">REJECT Only</option>
              <option value="ESCALATE_HITL">ESCALATE_HITL Only</option>
            </select>
          </div>

          <div className="max-h-72 overflow-y-auto divide-y divide-[var(--border)] text-xs">
            {decisions.map((d) => (
              <div key={d.id} className="flex items-start justify-between gap-3 py-2.5">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="font-mono font-medium">{d.external_code}</span>
                    <span className="text-[11px] text-[var(--text-muted)]">
                      {d.rule_ids.join(", ") || "MANDATE_OK"}
                    </span>
                  </div>
                  <p className="mt-0.5 text-[var(--text-muted)]">{d.reason}</p>
                </div>
                <span
                  className={`shrink-0 rounded px-2 py-0.5 text-[10px] font-semibold ${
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
            ))}
            {decisions.length === 0 && (
              <p className="py-6 text-center text-[var(--text-muted)]">No decisions found.</p>
            )}
          </div>
        </div>

        <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-5 lg:col-span-5">
          <div className="mb-3 flex items-center justify-between gap-2">
            <h2 className="text-sm font-semibold">SHA-256 Hash-Chain Audit</h2>
            <div className="flex items-center gap-1.5">
              <select
                value={auditAccount}
                onChange={(e) => setAuditAccount(e.target.value)}
                className="rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] px-2.5 py-1 font-mono text-xs focus:outline-none"
              >
                {(accountCodes.length > 0 ? accountCodes : ["ACCT_0001"]).map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
              <Tooltip
                align="right"
                text="Recompute SHA-256 hash links from genesis for the selected account to verify tamper integrity"
              >
                <button
                  type="button"
                  onClick={() => loadAudit(auditAccount, true)}
                  className="rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] px-2.5 py-1 text-xs hover:text-[var(--text-primary)]"
                >
                  Verify
                </button>
              </Tooltip>
            </div>
          </div>

          {auditError && (
            <p className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-400">
              {auditError}
            </p>
          )}

          {auditResult && (
            <div className="space-y-3 text-xs">
              <div className="flex items-center justify-between rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)] p-3">
                <div>
                  <div className="font-mono font-semibold">{auditResult.account_chain_key}</div>
                  <div className="flex items-center gap-1.5 text-[11px] text-[var(--text-muted)] tabular-nums">
                    <span>
                      {auditResult.event_count} events · Head{" "}
                      {auditResult.head_hash?.slice(0, 12) ?? "N/A"}
                    </span>
                    {auditResult.head_hash && (
                      <button
                        type="button"
                        onClick={() =>
                          handleCopy(auditResult.account_chain_key, auditResult.head_hash ?? "")
                        }
                        aria-label="Copy head SHA-256 hash"
                        className="rounded p-0.5 hover:text-[var(--text-primary)]"
                      >
                        {copiedKey === auditResult.account_chain_key ? (
                          <Check className="h-3 w-3 text-emerald-500" />
                        ) : (
                          <Copy className="h-3 w-3" />
                        )}
                      </button>
                    )}
                  </div>
                </div>
                <span
                  className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                    auditResult.intact
                      ? "bg-emerald-500/15 text-emerald-500"
                      : "bg-rose-500/15 text-rose-400"
                  }`}
                >
                  {auditResult.intact ? "INTACT" : "TAMPERED"}
                </span>
              </div>

              <div className="max-h-52 overflow-y-auto divide-y divide-[var(--border)]">
                {auditResult.recent_events.map((ev) => (
                  <div key={ev.seq_no} className="py-2">
                    <div className="flex justify-between font-mono text-[11px]">
                      <span>
                        #{ev.seq_no} · {ev.event_type}
                      </span>
                      <span className="text-[var(--text-muted)]">{ev.event_hash.slice(0, 10)}</span>
                    </div>
                    <div className="mt-0.5 text-[10px] text-[var(--text-muted)] tabular-nums">
                      {ev.actor} · {ev.created_at_iso} · prev {ev.prev_hash.slice(0, 10)}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
