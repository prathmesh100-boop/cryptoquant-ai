export const API_BASE: string = import.meta.env.VITE_API_BASE ?? "";

// Market-data endpoints. Defaults to Delta India production; the server tells us the right ones for the
// signed-in user's current mode/account (paper feed, or their exchange's testnet/live/global feed).
export const feed = {
  ws: import.meta.env.VITE_DELTA_WS ?? "wss://socket.india.delta.exchange",
  rest: import.meta.env.VITE_DELTA_REST ?? (import.meta.env.DEV ? "/delta" : "https://api.india.delta.exchange"),
};
export function setFeed(urls?: { ws?: string; rest?: string }) {
  if (urls?.ws) feed.ws = urls.ws;
  if (urls?.rest) feed.rest = import.meta.env.DEV && urls.rest.includes("api.india.delta.exchange") ? "/delta" : urls.rest;
}

export const TIMEFRAMES = ["5m", "15m", "1h", "4h"] as const;
export type Timeframe = (typeof TIMEFRAMES)[number];
export const TF_SECONDS: Record<string, number> = { "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400 };
