export function formatCurrencyCompact(value: number): string {
  if (Math.abs(value) >= 1_000_000_000) {
    return `$${(value / 1_000_000_000).toFixed(2)}B`;
  }
  if (Math.abs(value) >= 1_000_000) {
    return `$${(value / 1_000_000).toFixed(2)}M`;
  }
  return `$${value.toLocaleString("en-US", { maximumFractionDigits: 0 })}`;
}

export function formatCurrencyFull(value: number): string {
  return `$${value.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

export function formatPct(ratio: number, digits: number = 2): string {
  return `${(ratio * 100).toFixed(digits)}%`;
}

export function formatSourceLabel(source: string): string {
  if (source === "yfinance") return "Real ETFs (yfinance)";
  if (source.startsWith("csv:")) return `CSV (${source.slice(4)})`;
  if (source.startsWith("synthetic")) return "Synthetic + Shocks";
  if (source === "none") return "Unseeded";
  return source;
}

export const ALL_ASSETS = [
  "GSEC",
  "AAA_BOND",
  "AA_BOND",
  "HY_CREDIT",
  "LARGE_CAP",
  "MID_CAP",
  "INTL_EQ",
  "GOLD",
  "REIT_INVIT",
  "TBILL_CASH",
  "ESG_EQ",
  "GREEN_BOND",
] as const;

export const ARCHETYPE_LABELS = [
  "CONSERVATIVE",
  "MODERATE",
  "GROWTH",
  "AGGRESSIVE",
  "ESG_INSTITUTIONAL",
] as const;

export const ARCHETYPE_DEFAULTS: Record<
  (typeof ARCHETYPE_LABELS)[number],
  {
    maxEquity: string;
    minCash: string;
    maxSingle: string;
    maxDrawdown: string;
    maxFiDuration: string;
    esgLabel: string;
    hyLabel: string;
  }
> = {
  CONSERVATIVE: {
    maxEquity: "20%",
    minCash: "10%",
    maxSingle: "25%",
    maxDrawdown: "8%",
    maxFiDuration: "5.0y",
    esgLabel: "All",
    hyLabel: "No HY",
  },
  MODERATE: {
    maxEquity: "50%",
    minCash: "5%",
    maxSingle: "25%",
    maxDrawdown: "15%",
    maxFiDuration: "6.0y",
    esgLabel: "All",
    hyLabel: "No HY",
  },
  GROWTH: {
    maxEquity: "80%",
    minCash: "3%",
    maxSingle: "25%",
    maxDrawdown: "22%",
    maxFiDuration: "7.0y",
    esgLabel: "All",
    hyLabel: "HY+",
  },
  AGGRESSIVE: {
    maxEquity: "90%",
    minCash: "2%",
    maxSingle: "30%",
    maxDrawdown: "30%",
    maxFiDuration: "8.0y",
    esgLabel: "All",
    hyLabel: "HY+",
  },
  ESG_INSTITUTIONAL: {
    maxEquity: "45%",
    minCash: "8%",
    maxSingle: "25%",
    maxDrawdown: "12%",
    maxFiDuration: "5.5y",
    esgLabel: "ESG Only",
    hyLabel: "No HY",
  },
};
