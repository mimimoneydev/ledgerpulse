export const CURRENCY_META: Record<string, { symbol: string; color: string; decimals: number }> = {
  UGX: { symbol: "UGX", color: "#facc15", decimals: 0 },
  KES: { symbol: "KES", color: "#10b981", decimals: 0 },
  NGN: { symbol: "NGN", color: "#38bdf8", decimals: 0 },
  USD: { symbol: "$", color: "#34d399", decimals: 2 },
  USDC: { symbol: "USDC", color: "#38bdf8", decimals: 2 },
};

export function formatCurrency(amount: number, currency: string, compact = false): string {
  const decimals = currency === "USD" || currency === "USDC" ? 2 : 0;
  if (compact) {
    if (Math.abs(amount) >= 1_000_000) return `${currency} ${(amount / 1_000_000).toFixed(2)}M`;
    if (Math.abs(amount) >= 1_000) return `${currency} ${(amount / 1_000).toFixed(1)}K`;
  }
  return `${currency === "USD" ? "$" : currency + " "}${amount.toLocaleString("en-US", {
    minimumFractionDigits: currency === "USD" || currency === "USDC" ? decimals : 0,
    maximumFractionDigits: decimals,
  })}`;
}

export function formatNumber(amount: number, decimals?: number): string {
  const d = decimals ?? (Number.isInteger(amount) ? 0 : 2);
  return amount.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
}

export function formatUsd(amount: number, compact = false): string {
  if (compact) {
    if (Math.abs(amount) >= 1_000_000) return `$${(amount / 1_000_000).toFixed(2)}M`;
    if (Math.abs(amount) >= 1_000) return `$${(amount / 1_000).toFixed(1)}K`;
  }
  return `$${amount.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function shortHash(hash?: string | null, head = 8, tail = 6): string {
  if (!hash) return "—";
  if (hash.length <= head + tail + 2) return hash;
  return `${hash.slice(0, head)}…${hash.slice(-tail)}`;
}

export function formatTime(iso?: string): string {
  if (!iso) return "";
  try {
    const d = new Date(iso);
    return d.toLocaleTimeString("en-GB", { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });
  } catch {
    return iso.slice(11, 19);
  }
}
