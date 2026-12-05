import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api/client";
import { GovernanceView } from "./components/GovernanceView";
import { HeaderNav, type ActiveTab } from "./components/HeaderNav";
import { HomeView } from "./components/HomeView";
import { OverviewView } from "./components/OverviewView";
import { PortfoliosView } from "./components/PortfoliosView";
import { ToastBanner, type ToastMessage, type ToastTone } from "./components/ToastBanner";
import type { OverviewResponse, PortfolioSummary } from "./types/api";

export default function App() {
  const [activeTab, setActiveTab] = useState<ActiveTab>("home");
  const [isDark, setIsDark] = useState(true);
  const [readyStatus, setReadyStatus] = useState<"ready" | "degraded" | "loading">("loading");
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [portfolios, setPortfolios] = useState<PortfolioSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [lastSyncedAt, setLastSyncedAt] = useState<string | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);
  const [toasts, setToasts] = useState<ToastMessage[]>([]);
  const nextToastId = useRef(1);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", isDark);
  }, [isDark]);

  const dismissToast = useCallback((id: number) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const pushToast = useCallback(
    (tone: ToastTone, title: string, detail?: string) => {
      const id = nextToastId.current++;
      setToasts((prev) => [...prev.slice(-2), { id, tone, title, detail }]);
      window.setTimeout(() => {
        dismissToast(id);
      }, 6000);
    },
    [dismissToast],
  );

  const refreshAll = useCallback(async () => {
    setRefreshing(true);
    try {
      setApiError(null);
      const [readyRes, ovRes, portRes] = await Promise.all([
        api.getReady(),
        api.getOverview(),
        api.listPortfolios(),
      ]);
      setReadyStatus(readyRes.status);
      setOverview(ovRes);
      setPortfolios(portRes.portfolios);
      setLastSyncedAt(
        new Date().toLocaleTimeString([], {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }),
      );
    } catch (err) {
      setReadyStatus("degraded");
      setApiError(err instanceof Error ? err.message : "Backend API unavailable");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  const handleClientOnboarded = async () => {
    await refreshAll();
  };

  return (
    <div className="min-h-screen bg-[var(--bg)] text-[var(--text-primary)]">
      <ToastBanner toasts={toasts} onDismiss={dismissToast} />

      <HeaderNav
        activeTab={activeTab}
        onSelectTab={setActiveTab}
        isDark={isDark}
        onToggleTheme={() => setIsDark((d) => !d)}
        readyStatus={readyStatus}
        marketSource={overview?.market_source ?? "none"}
        pendingCount={overview?.pending_approvals_count ?? 0}
        refreshing={refreshing}
        lastSyncedAt={lastSyncedAt}
        onRefresh={refreshAll}
      />

      <main className="mx-auto max-w-7xl px-4 py-6 sm:px-6">
        {apiError && (
          <div className="mb-5 rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-400">
            API connection issue: {apiError}
          </div>
        )}

        {activeTab === "home" && (
          <HomeView overview={overview} onNavigate={setActiveTab} />
        )}

        {activeTab === "overview" && (
          <OverviewView
            overview={overview}
            loading={loading}
            onJumpToGovernance={() => setActiveTab("governance")}
          />
        )}

        {activeTab === "portfolios" && (
          <PortfoliosView
            portfolios={portfolios}
            onClientOnboarded={handleClientOnboarded}
            onNotify={pushToast}
          />
        )}

        {activeTab === "governance" && (
          <GovernanceView
            accountCodes={portfolios.map((p) => p.external_code)}
            onStateMutated={refreshAll}
            onNotify={pushToast}
          />
        )}
      </main>
    </div>
  );
}
