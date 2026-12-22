import { API_BASE } from "./config";
import { clearToken, getToken } from "./api";
import type { SocketStatus } from "./deltaSocket";

export type BotMessage = { topic: string; data: unknown };

/** Push channel from your FastAPI backend (/api/ws). First message authenticates; no token in the URL. */
export class BotSocket {
  private ws: WebSocket | null = null;
  private stopped = false;
  private backoff = 1000;
  private timer: number | undefined;
  private watchdog: number | undefined;
  private lastMsg = 0;
  private msgFns = new Set<(m: BotMessage) => void>();
  private statusFns = new Set<(s: SocketStatus) => void>();
  status: SocketStatus = "closed";

  static url(): string {
    if (API_BASE) return API_BASE.replace(/^http/, "ws") + "/api/ws";
    return `${window.location.protocol === "https:" ? "wss" : "ws"}://${window.location.host}/api/ws`;
  }

  onMessage(fn: (m: BotMessage) => void) { this.msgFns.add(fn); return () => { this.msgFns.delete(fn); }; }
  onStatus(fn: (s: SocketStatus) => void) { this.statusFns.add(fn); return () => { this.statusFns.delete(fn); }; }
  private set(s: SocketStatus) { this.status = s; this.statusFns.forEach((f) => f(s)); }

  start() {
    this.stopped = false;
    this.connect();
    // the server pushes at least every ~2s while healthy; silence means a dead connection
    this.watchdog = window.setInterval(() => {
      if (this.ws && this.status === "open" && Date.now() - this.lastMsg > 20_000) this.ws.close();
    }, 5000);
  }

  stop() {
    this.stopped = true;
    window.clearTimeout(this.timer); window.clearInterval(this.watchdog);
    this.ws?.close(); this.ws = null; this.set("closed");
  }

  private connect() {
    if (this.stopped) return;
    this.set("connecting");
    const ws = new WebSocket(BotSocket.url());
    this.ws = ws;
    ws.onopen = () => { this.lastMsg = Date.now(); ws.send(JSON.stringify({ type: "auth", token: getToken() })); };
    ws.onmessage = (ev) => {
      this.lastMsg = Date.now();
      let m: BotMessage;
      try { m = JSON.parse(String(ev.data)); } catch { return; }
      if (m.topic === "hello") { this.backoff = 1000; this.set("open"); return; }
      this.msgFns.forEach((f) => f(m));
    };
    ws.onclose = (ev) => {
      this.ws = null; this.set("closed");
      if (this.stopped) return;
      if (ev.code === 4401) { clearToken(); window.dispatchEvent(new Event("cq-auth-lost")); return; }
      this.timer = window.setTimeout(() => this.connect(), this.backoff);
      this.backoff = Math.min(this.backoff * 2, 15_000);
    };
    ws.onerror = () => ws.close();
  }
}
