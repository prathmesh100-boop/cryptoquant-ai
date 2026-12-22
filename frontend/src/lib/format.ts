export const num = (v: number | null | undefined, d = 2): string =>
  v == null || Number.isNaN(v) ? "–" : v.toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d });

export const signed = (v: number | null | undefined, d = 2): string =>
  v == null || Number.isNaN(v) ? "–" : (v > 0 ? "+" : "") + num(v, d);

export const pct = (v: number | null | undefined, d = 1): string =>
  v == null || Number.isNaN(v) ? "–" : (v * 100).toFixed(d) + "%";

export const price = (v: number | null | undefined): string => {
  if (v == null || Number.isNaN(v)) return "–";
  const d = Math.abs(v) >= 1000 ? 2 : Math.abs(v) >= 1 ? 3 : 5;
  return v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: d });
};

export const tone = (v: number | null | undefined): string =>
  v == null || v === 0 ? "" : v > 0 ? "text-up" : "text-down";

export const fmtTime = (ts: number | null | undefined): string =>
  ts ? new Date(ts * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "–";

export const ago = (ts: number | null | undefined): string => {
  if (!ts) return "–";
  const s = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
  return `${Math.floor(s / 86400)}d`;
};

export const sign = (side: string): 1 | -1 => (side === "LONG" ? 1 : -1);
