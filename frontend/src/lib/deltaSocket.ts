// Browser WebSocket client for Delta Exchange India PRODUCTION public market data.
// Public channels only (no API keys). Auto-reconnects and detects stale streams.

export interface Candle { time: number; open: number; high: number; low: number; close: number; volume: number }
export interface Tick { symbol: string; mark?: number; last?: number; ts: number }
export type SocketStatus = "connecting" | "open" | "closed";

type TickFn = (t: Tick) => void;
type CandleFn = (symbol: string, tf: string, c: Candle) => void;
type StatusFn = (s: SocketStatus) => void;

const toSeconds = (v: unknown): number => {
  const n = Number(v);
  if (!Number.isFinite(n)) return NaN;
  if (n > 1e14) return Math.floor(n / 1e6);   // microseconds
  if (n > 1e11) return Math.floor(n / 1e3);   // milliseconds
  return Math.floor(n);
};
const f = (v: unknown): number | undefined => {
  const n = Number(v);
  return Number.isFinite(n) && v !== null && v !== "" ? n : undefined;
};

export class DeltaSocket {
  private ws: WebSocket | null = null;
  private symbols: string[] = [];
  private tf = "15m";
  private backoff = 1000;
  private stopped = false;
  private lastMsg = 0;
  private timer: number | undefined;
  private watchdog: number | undefined;
  private tickFns = new Set<TickFn>();
  private candleFns = new Set<CandleFn>();
  private statusFns = new Set<StatusFn>();
  status: SocketStatus = "closed";

  constructor(private url: string) {}

  onTick(fn: TickFn) { this.tickFns.add(fn); return () => { this.tickFns.delete(fn); }; }
  onCandle(fn: CandleFn) { this.candleFns.add(fn); return () => { this.candleFns.delete(fn); }; }
  onStatus(fn: StatusFn) { this.statusFns.add(fn); return () => { this.statusFns.delete(fn); }; }

  private setStatus(s: SocketStatus) { this.status = s; this.statusFns.forEach((fn) => fn(s)); }

  /** Change what we subscribe to. Reconnects cleanly if it differs. */
  configure(symbols: string[], tf: string) {
    const same = tf === this.tf && symbols.length === this.symbols.length && symbols.every((s, i) => s === this.symbols[i]);
    this.symbols = symbols; this.tf = tf;
    if (!symbols.length) return;
    if (!this.ws) this.connect();
    else if (!same) { this.backoff = 500; this.ws.close(); }
  }

  start() {
    this.stopped = false;
    this.watchdog = window.setInterval(() => {
      if (this.ws && this.status === "open" && Date.now() - this.lastMsg > 30_000) this.ws.close();
    }, 5000);
  }

  stop() {
    this.stopped = true;
    window.clearTimeout(this.timer); window.clearInterval(this.watchdog);
    this.ws?.close(); this.ws = null; this.setStatus("closed");
  }

  private connect() {
    if (this.stopped || !this.symbols.length) return;
    this.setStatus("connecting");
    const ws = new WebSocket(this.url);
    this.ws = ws;
    ws.onopen = () => {
      this.lastMsg = Date.now(); this.backoff = 1000; this.setStatus("open");
      ws.send(JSON.stringify({ type: "enable_heartbeat" }));
      ws.send(JSON.stringify({
        type: "subscribe",
        payload: { channels: [
          { name: "v2/ticker", symbols: this.symbols },
          { name: `candlestick_${this.tf}`, symbols: this.symbols },
        ] },
      }));
    };
    ws.onmessage = (ev) => { this.lastMsg = Date.now(); this.handle(ev.data); };
    ws.onclose = () => {
      this.ws = null; this.setStatus("closed");
      if (this.stopped) return;
      this.timer = window.setTimeout(() => this.connect(), this.backoff);
      this.backoff = Math.min(this.backoff * 2, 30_000);
    };
    ws.onerror = () => ws.close();
  }

  private handle(raw: unknown) {
    let m: Record<string, unknown>;
    try { m = JSON.parse(String(raw)); } catch { return; }
    const type = String(m.type ?? "");
    const symbol = String(m.symbol ?? "");
    if (type === "v2/ticker" && symbol) {
      const t: Tick = { symbol, mark: f(m.mark_price), last: f(m.close) ?? f(m.last_price), ts: Date.now() };
      this.tickFns.forEach((fn) => fn(t));
    } else if (type.startsWith("candlestick_") && symbol) {
      const time = toSeconds(m.candle_start_time ?? m.start_time ?? m.time);
      const o = f(m.open), h = f(m.high), l = f(m.low), c = f(m.close);
      if (Number.isNaN(time) || o == null || h == null || l == null || c == null) return;
      const candle: Candle = { time, open: o, high: h, low: l, close: c, volume: f(m.volume) ?? 0 };
      this.candleFns.forEach((fn) => fn(symbol, type.slice("candlestick_".length), candle));
    }
  }
}
