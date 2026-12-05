import type {
  ApprovalResumeResponse,
  AuditVerifyResponse,
  ClientOnboardRequest,
  ClientOnboardResponse,
  ComplianceLogResponse,
  MarketCsvUploadResponse,
  OverviewResponse,
  PendingApprovalItem,
  PendingApprovalsResponse,
  PortfolioHoldingsResponse,
  PortfolioListResponse,
  PortfolioMetricsResponse,
  ReadyResponse,
  SimulationRunRequest,
  SimulationRunResponse,
  SseCycleEvent,
} from "../types/api";

const FIELD_LABELS: Record<string, string> = {
  external_code: "Account Code",
  name: "Client Name",
  archetype: "Archetype",
  initial_aum: "Initial AUM",
  restricted_tickers: "Restricted Assets",
  csv_content: "CSV File",
  accounts: "Accounts",
  days: "Trading Days",
  reviewer: "Reviewer",
  notes: "Notes",
};

interface ValidationIssue {
  loc?: (string | number)[];
  msg?: string;
}

function formatValidationIssue(issue: ValidationIssue): string {
  const loc = Array.isArray(issue.loc) ? issue.loc : [];
  const rawField = [...loc].reverse().find((part) => typeof part === "string" && part !== "body");
  const label =
    typeof rawField === "string"
      ? (FIELD_LABELS[rawField] ?? rawField.replace(/_/g, " "))
      : "Field";
  const msg = typeof issue.msg === "string" ? issue.msg : "Invalid value";
  return `${label}: ${msg}`;
}

async function extractErrorMessage(resp: Response): Promise<string> {
  let message = `Request failed (HTTP ${resp.status})`;
  try {
    const data = (await resp.json()) as { detail?: unknown };
    if (typeof data.detail === "string") {
      message = data.detail;
    } else if (Array.isArray(data.detail)) {
      const formatted = data.detail
        .map((item) => formatValidationIssue(item as ValidationIssue))
        .filter(Boolean);
      if (formatted.length > 0) {
        message = formatted.join(" · ");
      }
    } else if (data.detail && typeof data.detail === "object") {
      message = JSON.stringify(data.detail);
    }
  } catch {
    // keep default HTTP status message
  }
  return message;
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    ...init,
  });
  if (!resp.ok) {
    throw new Error(await extractErrorMessage(resp));
  }
  return (await resp.json()) as T;
}

export const api = {
  getReady: () => requestJson<ReadyResponse>("/ready"),
  getOverview: () => requestJson<OverviewResponse>("/api/v1/overview"),
  listPortfolios: () => requestJson<PortfolioListResponse>("/api/v1/portfolios"),
  getHoldings: (id: number) =>
    requestJson<PortfolioHoldingsResponse>(`/api/v1/portfolios/${id}/holdings`),
  getMetrics: (id: number) =>
    requestJson<PortfolioMetricsResponse>(`/api/v1/portfolios/${id}/metrics`),
  onboardClient: (payload: ClientOnboardRequest) =>
    requestJson<ClientOnboardResponse>("/api/v1/portfolios/onboard", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listComplianceDecisions: (verdict: string = "ALL", limit: number = 50) =>
    requestJson<ComplianceLogResponse>(
      `/api/v1/compliance/decisions?verdict=${encodeURIComponent(verdict)}&limit=${limit}`,
    ),
  listPendingApprovals: () =>
    requestJson<PendingApprovalsResponse>("/api/v1/approvals/pending"),
  triggerDemoInterrupt: (externalCode: string = "ACCT_0001") =>
    requestJson<PendingApprovalItem>(
      `/api/v1/approvals/demo-interrupt?external_code=${encodeURIComponent(externalCode)}`,
      { method: "POST" },
    ),
  resumeApproval: (threadId: string, approved: boolean, reviewer: string, notes: string) =>
    requestJson<ApprovalResumeResponse>(
      `/api/v1/approvals/${encodeURIComponent(threadId)}/resume`,
      {
        method: "POST",
        body: JSON.stringify({ approved, reviewer, notes }),
      },
    ),
  verifyAuditChain: (accountId: string) =>
    requestJson<AuditVerifyResponse>(
      `/api/v1/audit/${encodeURIComponent(accountId)}/verify`,
    ),
  uploadMarketCsv: (csvContent: string, filename: string) =>
    requestJson<MarketCsvUploadResponse>("/api/v1/simulations/upload-csv", {
      method: "POST",
      body: JSON.stringify({ csv_content: csvContent, filename }),
    }),
};

export async function streamSimulation(
  payload: SimulationRunRequest,
  handlers: {
    onCycle: (event: SseCycleEvent) => void;
    onComplete: (summary: SimulationRunResponse) => void;
    onError: (detail: string) => void;
  },
): Promise<void> {
  const resp = await fetch("/api/v1/simulations/run", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: JSON.stringify({ ...payload, stream: true }),
  });

  if (!resp.ok || !resp.body) {
    throw new Error(await extractErrorMessage(resp));
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const frames = buffer.split("\n\n");
    buffer = frames.pop() ?? "";

    for (const frame of frames) {
      const eventLine = frame.split("\n").find((l) => l.startsWith("event: "));
      const dataLine = frame.split("\n").find((l) => l.startsWith("data: "));
      if (!eventLine || !dataLine) continue;

      const eventType = eventLine.slice(7).trim();
      const rawJson = dataLine.slice(6);
      if (eventType === "cycle") {
        handlers.onCycle(JSON.parse(rawJson) as SseCycleEvent);
      } else if (eventType === "complete") {
        handlers.onComplete(JSON.parse(rawJson) as SimulationRunResponse);
      } else if (eventType === "error") {
        const err = JSON.parse(rawJson) as { detail?: string };
        handlers.onError(err.detail ?? "Simulation stream error");
      }
    }
  }
}
