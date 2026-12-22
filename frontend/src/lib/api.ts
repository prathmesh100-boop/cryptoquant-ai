import { API_BASE } from "./config";

// ---- types mirror the FastAPI responses ----
export interface AccountRef { id: number; label: string; env: "testnet" | "live"; region: string }
export interface Status {
  mode: "paper" | "live"; env: string; label: "PAPER" | "TESTNET" | "LIVE"; account: AccountRef | null;
  state: "running" | "paused" | "halted" | "offline";
  halt_reason: string; heartbeat_age: number | null; last_heartbeat?: number | null; open_positions: number;
  engine_status?: string; engine_error?: string; platform_halt?: boolean;
  symbols: string[]; timeframe: string; feed_urls?: { ws: string; rest: string };
  equity?: number; peak?: number; day_pnl?: number; drawdown?: number; risk_exposure?: number;
  prices?: Record<string, number>; ts?: number;
  feed?: Feed;
}
export interface Feed {
  mode: "ws" | "rest_fallback" | "rest"; ws_connected: boolean; healthy: boolean;
  last_msg_age: number | null; last_rest_age: number | null; reconnects: number;
  price_age: Record<string, number>; pending: number;
}
export interface Position {
  id: number; mode: string; symbol: string; product_id: number; side: "LONG" | "SHORT";
  units: number; contracts: number; entry: number; stop: number; initial_stop: number; tp: number;
  liq: number; margin: number; risk_amt: number; entry_fee: number; funding: number;
  entry_ts: number; signal_ts: number; mark: number | null; unrealized: number | null;
}
export interface OpenOrder {
  id: number; client_order_id: string; exchange_order_id: string | null; symbol: string; side: string;
  size: number; price: number | null; status: string; kind: string; mode: string;
}
export interface PositionCloseResult {
  status: "closed" | "partial" | "pending" | "already_closed" | "busy" | "failed" | "queued";
  position_id?: number; mode?: string; symbol?: string; exit_price?: number; remaining_contracts?: number;
  exchange_order_id?: string; order_state?: string; message?: string; command_id?: number;
}
export interface Trade {
  id: number; mode: string; symbol: string; side: "LONG" | "SHORT"; units: number;
  entry: number; exit: number; entry_ts: number; exit_ts: number;
  gross: number; fees: number; funding: number; pnl: number; r: number; reason: string; estimated: boolean;
}
export interface SignalRow {
  id: number; symbol: string; timeframe: string; ts: number; side: "LONG" | "SHORT";
  entry: number; stop: number; tp: number; action: string; reason: string;
}
export interface EventRow { id: number; ts: number; level: string; kind: string; message: string }
export interface EquityPoint { ts: number; equity: number }
export interface Stats {
  trades: number; win_rate: number | null; profit_factor: number | null; avg_r: number | null;
  total_pnl: number; best?: number; worst?: number;
}
export interface BotConfig {
  mode: string; env: string; symbols: string[]; timeframe: string;
  risk: Record<string, number | boolean>; strategy: Record<string, number | boolean>; live_capital_cap: number;
}
export interface User { id: number; email: string; role: "user" | "admin"; status: string; created_at: number; last_login_at: number | null }
export interface ExchangeAccount {
  id: number; label: string; exchange: string; region: string; env: "testnet" | "live"; key_hint: string;
  status: "unverified" | "verified" | "failed"; last_verified_at: number | null; last_error: string;
  no_withdraw_attested: boolean; created_at: number;
}
export interface Balance { asset: string; balance: number; available: number }
export interface UserSettings {
  mode: "paper" | "live"; live_account_id: number | null; symbols: string[]; risk: Record<string, number>;
  paper_equity: number; live_capital_cap: number; telegram_chat_id: string; version: number; promoted_at: number | null;
  symbol_universe: string[]; limits: Record<string, [number, number]>; strategy: Record<string, number | boolean>;
  timeframe: string; promotion: { min_trades: number; min_days: number; min_profit_factor: number; require_positive_pnl: boolean };
  platform: { allow_real_money: boolean; telegram_enabled: boolean };
}
export interface ModeCheck { label: string; value: string; ok: boolean; detail: string; blocking: boolean }
export interface PaperReport {
  trades: number; days: number; win_rate: number | null; profit_factor: number | null; avg_r: number | null;
  total_pnl: number; max_drawdown: number; open_positions: number;
}
export interface ModeValidation {
  mode: string; target: string; ready: boolean; failures: string[]; warnings: string[]; checks: ModeCheck[];
  paper: PaperReport; account: AccountRef | null;
}
export interface SwitchRequest {
  mode: "paper" | "live"; phrase?: string; password?: string; ack_risk?: boolean; account_id?: number;
  live_capital_cap?: number; close_paper_positions?: boolean;
}
export interface ModeHistoryRow { ts: number; action: string; detail: { before?: { mode: string }; after?: { mode: string }; paper?: PaperReport; account?: AccountRef } }
export interface AdminOverview {
  users: number; active: number; live_bots: number; paper_bots: number; halt_live: boolean; allow_real_money: boolean;
  workers: Array<{ id: string; ts: number; bots: number; feeds: string[]; alive: boolean }>;
}
export interface AdminUser extends User { mode: string; engine: string; lease_owner: string | null }

// ---- auth ----
const KEY = "cq_token";
export const getToken = (): string => localStorage.getItem(KEY) ?? "";
export const setToken = (t: string): void => localStorage.setItem(KEY, t);
export const clearToken = (): void => localStorage.removeItem(KEY);
export class AuthError extends Error {}

async function req<T>(path: string, init?: RequestInit, timeoutMs = 15000, authed = true): Promise<T> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  let r: Response;
  try {
    r = await fetch(`${API_BASE}/api${path}`, {
      ...init,
      signal: init?.signal ?? controller.signal,
      headers: { ...(authed ? { Authorization: `Bearer ${getToken()}` } : {}), "Content-Type": "application/json", ...(init?.headers ?? {}) },
    });
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw new Error("The request timed out. Check your connection and try again.");
    throw new Error(`Cannot reach the server: ${(e as Error).message || String(e)}`);
  } finally { window.clearTimeout(timer); }
  if (r.status === 401 && authed) {
    clearToken();
    window.dispatchEvent(new Event("cq-auth-lost"));
    throw new AuthError("Your session has expired. Please sign in again.");
  }
  if (!r.ok) {
    const body = await r.text();
    let message = body || `HTTP ${r.status}`;
    try {
      const detail = (JSON.parse(body) as { detail?: string | { message?: string; failures?: string[] } }).detail;
      if (typeof detail === "string") message = detail;
      else if (detail && typeof detail === "object") message = detail.failures?.length ? detail.failures.join("\n") : detail.message ?? message;
    } catch { /* keep raw body */ }
    throw new Error(message);
  }
  return (await r.json()) as T;
}
const post = <T>(path: string, body?: unknown, timeout?: number) =>
  req<T>(path, { method: "POST", body: JSON.stringify(body ?? {}) }, timeout);

export const api = {
  // auth (no token needed for register/login)
  register: (email: string, password: string, accept_terms: boolean) =>
    req<{ token: string; user: User }>("/auth/register", { method: "POST", body: JSON.stringify({ email, password, accept_terms }) }, 15000, false),
  login: (email: string, password: string) =>
    req<{ token: string; user: User }>("/auth/login", { method: "POST", body: JSON.stringify({ email, password }) }, 15000, false),
  me: () => req<User & { registration_open: boolean }>("/auth/me"),
  logoutAll: () => post<{ ok: boolean }>("/auth/logout-all"),
  changePassword: (current_password: string, new_password: string) =>
    post<{ token: string }>("/auth/change-password", { current_password, new_password }),

  // exchange accounts
  accounts: () => req<{ accounts: ExchangeAccount[]; egress_ip: string; max_accounts: number }>("/exchange/accounts"),
  addAccount: (b: { label: string; region: string; env: string; api_key: string; api_secret: string; no_withdraw_attested: boolean; password: string }) =>
    post<{ account: ExchangeAccount; balances: Balance[] }>("/exchange/accounts", b, 30000),
  verifyAccount: (id: number) => post<{ status: string; error: string; balances: Balance[] }>(`/exchange/accounts/${id}/verify`, {}, 30000),
  deleteAccount: (id: number, password: string) =>
    req<{ deleted: boolean }>(`/exchange/accounts/${id}`, { method: "DELETE", headers: { "X-Confirm-Password": password } }),

  // settings & mode
  settings: () => req<UserSettings>("/settings"),
  saveSettings: (b: Partial<Pick<UserSettings, "symbols" | "risk" | "paper_equity" | "live_capital_cap" | "telegram_chat_id">>) =>
    req<UserSettings>("/settings", { method: "PUT", body: JSON.stringify(b) }),
  modeValidation: (target: "paper" | "live", account_id?: number, cap?: number) => {
    const q = new URLSearchParams({ target });
    if (account_id != null) q.set("account_id", String(account_id));
    if (cap != null) q.set("live_capital_cap", String(cap));
    return req<ModeValidation>(`/mode/validation?${q}`, undefined, 30000);
  },
  switchMode: (b: SwitchRequest) =>
    post<{ mode: string; changed: boolean; starts_paused?: boolean }>("/mode", { ...b, confirm: true }, 60000),
  modeHistory: () => req<ModeHistoryRow[]>("/mode/history"),

  // trading data
  status: () => req<Status>("/status"),
  positions: () => req<Position[]>("/positions"),
  orders: () => req<OpenOrder[]>("/orders"),
  closePosition: (id: number) => post<PositionCloseResult>(`/positions/${id}/close`, { confirm: true }, 40000),
  closeAllPositions: (confirmation: string) =>
    post<{ mode: string; requested: number; closed: number; remaining?: number; status: "closed" | "partial" | "queued"; results: PositionCloseResult[] }>(
      "/positions/close-all", { confirmation }, 70000),
  cancelOrder: (id: number) => post<{ id: number; status: string; confirmed: boolean }>(`/orders/${id}/cancel`, { confirm: true }, 40000),
  trades: (limit = 300) => req<Trade[]>(`/trades?limit=${limit}`),
  signals: (limit = 100) => req<SignalRow[]>(`/signals?limit=${limit}`),
  events: (limit = 150) => req<EventRow[]>(`/events?limit=${limit}`),
  equity: (hours = 168) => req<EquityPoint[]>(`/equity?hours=${hours}`),
  stats: () => req<Stats>("/stats"),
  config: () => req<BotConfig>("/config"),
  control: (action: "pause" | "resume" | "kill") => post<{ queued: string }>(`/bot/${action}`, { confirm: true }),

  // admin
  adminOverview: () => req<AdminOverview>("/admin/overview"),
  adminUsers: () => req<AdminUser[]>("/admin/users"),
  adminSetStatus: (id: number, status: "active" | "suspended") => post<{ id: number; status: string }>(`/admin/users/${id}/status`, { status }),
  adminHaltLive: (halt: boolean) => post<{ halt_live: boolean }>("/admin/halt-live", { halt }),
};
