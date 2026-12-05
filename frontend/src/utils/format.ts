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
