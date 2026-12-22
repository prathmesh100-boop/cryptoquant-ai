import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "./../App";
import { ThemeProvider } from "../hooks/theme";
import { ToastProvider } from "../hooks/toast";

const now = Math.floor(Date.now() / 1000);
const FIX: Record<string, unknown> = {
  "/api/status": {
    mode: "paper", env: "paper", label: "PAPER", account: null, state: "running", halt_reason: "", heartbeat_age: 3,
    engine_status: "running",
    open_positions: 1, symbols: ["BTCUSD", "ETHUSD"], timeframe: "15m",
    equity: 10250.5, peak: 10300, day_pnl: 120.25, drawdown: -0.005, risk_exposure: 0.01,
    prices: { BTCUSD: 60000, ETHUSD: 3000 }, ts: now,
  },
  "/api/positions": [{
    id: 1, mode: "paper", symbol: "BTCUSD", product_id: 27, side: "LONG", units: 0.02, contracts: 20, entry: 60000,
    stop: 59000, initial_stop: 59000, tp: 62000, liq: 40000, margin: 400, risk_amt: 20, entry_fee: 0.6, funding: 0,
    entry_ts: now - 600, signal_ts: now - 900, mark: 60100, unrealized: 2,
  }],
  "/api/orders": [],
  "/api/trades": [
    { id: 1, mode: "paper", symbol: "BTCUSD", side: "LONG", units: 0.02, entry: 59000, exit: 60000, entry_ts: now - 5000, exit_ts: now - 4000, gross: 20, fees: 1, funding: 0, pnl: 19, r: 1.9, reason: "tp", estimated: false },
    { id: 2, mode: "paper", symbol: "ETHUSD", side: "SHORT", units: 1, entry: 3000, exit: 3050, entry_ts: now - 3000, exit_ts: now - 2000, gross: -50, fees: 1, funding: 0, pnl: -51, r: -1, reason: "stop", estimated: true },
  ],
  "/api/signals": [{ id: 1, symbol: "BTCUSD", timeframe: "15m", ts: now - 900, side: "LONG", entry: 60000, stop: 59000, tp: 62000, action: "opened", reason: "EMA trend up" }],
  "/api/events": [{ id: 1, ts: now - 100, level: "info", kind: "open", message: "[PAPER] OPEN LONG BTCUSD" }],
  "/api/equity": [{ ts: now - 120, equity: 10000 }, { ts: now - 60, equity: 10100 }, { ts: now, equity: 10250 }],
  "/api/stats": { trades: 2, win_rate: 0.5, profit_factor: 0.37, avg_r: 0.45, total_pnl: -32, best: 19, worst: -51 },
  "/api/config": {
    mode: "paper", env: "testnet", symbols: ["BTCUSD", "ETHUSD"], timeframe: "15m",
    risk: { risk_per_trade: 0.01, leverage: 3, max_open_positions: 2, max_same_direction: 2, daily_loss_limit: 0.03, max_drawdown_halt: 0.15 },
    strategy: { adx_min: 20, rr: 2 }, live_capital_cap: 0,
  },
};


const USER = { id: 1, email: "me@example.com", role: "user", status: "active", created_at: now, last_login_at: now, registration_open: true };
const PAPER = { trades: 12, days: 9.5, win_rate: 0.5, profit_factor: 1.4, avg_r: 0.3, total_pnl: 120, max_drawdown: 0.04, open_positions: 0 };
const SETTINGS = {
  mode: "paper", live_account_id: null, symbols: ["BTCUSD", "ETHUSD"], risk: { risk_per_trade: 0.01, leverage: 3, max_open_positions: 2, max_same_direction: 2, daily_loss_limit: 0.03, max_drawdown_halt: 0.15 },
  paper_equity: 10000, live_capital_cap: 0, telegram_chat_id: "", version: 1, promoted_at: null, symbol_universe: ["BTCUSD", "ETHUSD", "SOLUSD"],
  limits: { risk_per_trade: [0.001, 0.02], leverage: [1, 10], max_open_positions: [1, 5], max_same_direction: [1, 5], daily_loss_limit: [0.005, 0.1], max_drawdown_halt: [0.05, 0.3] },
  strategy: {}, timeframe: "15m", promotion: { min_trades: 10, min_days: 7, min_profit_factor: 0, require_positive_pnl: false }, platform: { allow_real_money: true, telegram_enabled: false },
};
const ACCT = { id: 5, label: "My key", exchange: "delta", region: "india", env: "live", key_hint: "…1234", status: "verified", last_verified_at: now, last_error: "", no_withdraw_attested: true, created_at: now };

let sockets: FakeWS[] = [];
class FakeWS {
  onopen: (() => void) | null = null; onmessage: ((e: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null; onerror: (() => void) | null = null; sent: string[] = [];
  constructor(public url: string) { sockets.push(this); setTimeout(() => this.onopen?.(), 0); }
  send(m: string) { this.sent.push(m); }
  close() { this.onclose?.(); }
  emit(o: unknown) { this.onmessage?.({ data: JSON.stringify(o) }); }
}
const botSocket = () => sockets.find((x) => x.url.includes("/api/ws")) as FakeWS;

const calls: Array<{ url: string; method: string; body?: string }> = [];
const ctl = { role: "user", accounts: [] as unknown[], ready: true, mode: "paper", loginOk: true };
const json = (o: unknown, status = 200) => new Response(JSON.stringify(o), { status });

function mockFetch() {
  vi.stubGlobal("WebSocket", FakeWS);
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, method: init?.method ?? "GET", body: init?.body as string | undefined });
    if (url.includes("/v2/history/candles")) return json({ result: [{ time: now - 900, open: 1.5, high: 2.5, low: 1, close: 2, volume: 12 }] });
    const path = url.replace(/\?.*/, "");
    const post = init?.method === "POST";
    if (path === "/api/auth/login") return ctl.loginOk ? json({ token: "tok", user: USER }) : json({ detail: "Invalid email or password." }, 401);
    if (path === "/api/auth/register") return json({ token: "tok", user: USER });
    if (path === "/api/auth/me") return json({ ...USER, role: ctl.role });
    if (path === "/api/exchange/accounts") return post ? json({ account: ACCT, balances: [{ asset: "USD", balance: 1000, available: 900 }] }) : json({ accounts: ctl.accounts, egress_ip: "203.0.113.7", max_accounts: 5 });
    if (path === "/api/settings") return json({ ...SETTINGS, mode: ctl.mode });
    if (path === "/api/mode/validation") {
      const live = url.includes("target=live");
      return json(live ? { mode: ctl.mode, target: "live", ready: ctl.ready, paper: PAPER, account: ACCT,
        failures: ctl.ready ? [] : ["Complete at least 10 paper trades before risking real money (3 so far)."],
        warnings: [], checks: [{ label: "Paper trades", value: ctl.ready ? "12 / 10" : "3 / 10", ok: ctl.ready, detail: "Complete at least 10 paper trades before risking real money (3 so far).", blocking: true },
          { label: "Exchange connection", value: "Healthy", ok: true, detail: "", blocking: true }] }
        : { mode: ctl.mode, target: "paper", ready: true, failures: [], warnings: [], checks: [{ label: "Open LIVE positions", value: "0", ok: true, detail: "", blocking: true }], paper: PAPER, account: null });
    }
    if (path === "/api/mode" && post) { ctl.mode = JSON.parse(String(init?.body)).mode; return json({ mode: ctl.mode, changed: true, starts_paused: ctl.mode === "live" }); }
    if (path === "/api/bot/kill") return json({ queued: "kill" });
    if (path === "/api/positions/1/close" && post) return json({ position_id: 1, mode: "paper", symbol: "BTCUSD", status: "closed" });
    if (path === "/api/status") return json({ ...(FIX[path] as object), mode: ctl.mode, label: ctl.mode.toUpperCase() });
    if (path.startsWith("/api/admin/")) return json(path.endsWith("overview") ? { users: 2, active: 2, live_bots: 0, paper_bots: 2, halt_live: false, allow_real_money: true, workers: [] } : []);
    const key = Object.keys(FIX).find((k) => path === k);
    return json(key ? FIX[key] : {});
  }));
}
const mount = () => render(<ThemeProvider><ToastProvider><App /></ToastProvider></ThemeProvider>);
const signedIn = () => { mockFetch(); localStorage.setItem("cq_token", "tok"); mount(); };
const goto = async (page: string) => act(async () => { window.location.hash = page; window.dispatchEvent(new HashChangeEvent("hashchange")); });
const openGear = async () => { await screen.findByText("10,250.50"); fireEvent.click(screen.getByRole("button", { name: "Open trading mode settings" })); return screen.findByText("Trading Mode"); };

beforeEach(() => { sockets = []; calls.length = 0; Object.assign(ctl, { role: "user", accounts: [], ready: true, mode: "paper", loginOk: true }); window.location.hash = ""; });

describe("authentication", () => {
  it("rejects bad credentials and stores no token", async () => {
    mockFetch(); ctl.loginOk = false; mount();
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "me@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "wrong-password" } });
    fireEvent.click(screen.getAllByText("Sign in").slice(-1)[0]);
    expect(await screen.findByText(/Invalid email or password/)).toBeTruthy();
    expect(localStorage.getItem("cq_token")).toBeNull();
  });

  it("signs in and keeps the JWT; there is no shared dashboard token any more", async () => {
    mockFetch(); mount();
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "me@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "Str0ng-Passw0rd!" } });
    fireEvent.click(screen.getAllByText("Sign in").slice(-1)[0]);
    expect(await screen.findByText("10,250.50")).toBeTruthy();
    expect(localStorage.getItem("cq_token")).toBe("tok");
    expect(screen.queryByPlaceholderText("shared dashboard token")).toBeNull();
  });

  it("registration needs matching passwords and an explicit risk acknowledgement", async () => {
    mockFetch(); mount();
    fireEvent.click(screen.getByRole("tab", { name: "Create account" }));
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "new@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "Str0ng-Passw0rd!" } });
    fireEvent.change(screen.getByLabelText("Confirm password"), { target: { value: "Str0ng-Passw0rd!" } });
    const submit = screen.getAllByText("Create account").slice(-1)[0] as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    fireEvent.click(screen.getByRole("checkbox"));
    expect(submit.disabled).toBe(false);
    fireEvent.click(submit);
    await waitFor(() => expect(calls.some((c) => c.url === "/api/auth/register" && JSON.parse(c.body!).accept_terms === true)).toBe(true));
  });
});

describe("dashboard", () => {
  it("renders overview with data and every page without crashing", async () => {
    signedIn();
    expect(await screen.findByText("10,250.50")).toBeTruthy();
    expect(screen.getByText("+120.25")).toBeTruthy();
    for (const page of ["market", "positions", "trades", "activity", "risk", "accounts", "settings", "overview"]) {
      await goto(page);
      await waitFor(() => expect(document.querySelector("main")).toBeTruthy());
    }
  });

  it("every request carries the user's bearer token", async () => {
    signedIn(); await screen.findByText("10,250.50");
    const fetchMock = globalThis.fetch as unknown as { mock: { calls: Array<[string, RequestInit]> } };
    const apiCalls = fetchMock.mock.calls.filter(([u]) => u.startsWith("/api/status"));
    expect(apiCalls.length).toBeGreaterThan(0);
    expect((apiCalls[0][1].headers as Record<string, string>).Authorization).toBe("Bearer tok");
  });

  it("uses exchange WebSocket prices and recomputes unrealized P&L live", async () => {
    signedIn(); await screen.findByText("10,250.50");
    await waitFor(() => expect(sockets.some((x) => x.url.includes("delta.exchange"))).toBe(true));
    const ws = sockets.find((x) => x.url.includes("delta.exchange")) as FakeWS;
    await waitFor(() => expect(ws.sent.some((m) => m.includes("v2/ticker") && m.includes("candlestick_15m"))).toBe(true));
    await act(async () => { ws.emit({ type: "v2/ticker", symbol: "BTCUSD", mark_price: "61000.5" }); await new Promise((r) => setTimeout(r, 500)); });
    await goto("positions");
    expect(await screen.findAllByText("+20.01")).toBeTruthy();
  });

  it("kill switch needs typing KILL and then POSTs", async () => {
    signedIn(); await screen.findByText("10,250.50");
    fireEvent.click(screen.getAllByText("Kill switch")[0]);
    const confirm = await screen.findByText(/Close everything/);
    expect((confirm as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByPlaceholderText("KILL"), { target: { value: "KILL" } });
    fireEvent.click(confirm);
    await waitFor(() => expect(calls.some((c) => c.url === "/api/bot/kill" && c.method === "POST")).toBe(true));
  });

  it("push channel authenticates with the JWT as its first message, never in the URL", async () => {
    signedIn(); await screen.findByText("10,250.50");
    await waitFor(() => expect(botSocket()).toBeTruthy());
    const bs = botSocket();
    await waitFor(() => expect(bs.sent.length).toBe(1));
    expect(JSON.parse(bs.sent[0])).toEqual({ type: "auth", token: "tok" });
    expect(bs.url).not.toContain("tok");
    await act(async () => { bs.emit({ topic: "hello", data: { ok: true } }); });
    await act(async () => { bs.emit({ topic: "status", data: { ...(FIX["/api/status"] as object), equity: 99999 } }); });
    expect(await screen.findByText("99,999.00")).toBeTruthy();
  });

  it("warns on stale data and REST fallback, and when the user's engine is down", async () => {
    signedIn(); await screen.findByText("10,250.50");
    const bs = botSocket();
    await act(async () => { bs.emit({ topic: "hello", data: {} }); });
    const feed = (o: object) => ({ ...(FIX["/api/status"] as object), feed: { mode: "ws", ws_connected: true, healthy: true, last_msg_age: 1, last_rest_age: 5, reconnects: 0, price_age: {}, pending: 0, ...o } });
    await act(async () => { bs.emit({ topic: "status", data: feed({ mode: "rest_fallback" }) }); });
    expect(await screen.findByText(/REST fallback \(WebSocket down\)/)).toBeTruthy();
    await act(async () => { bs.emit({ topic: "status", data: feed({ healthy: false }) }); });
    expect(await screen.findByText(/market data is stale/i)).toBeTruthy();
    await act(async () => { bs.emit({ topic: "status", data: { ...(FIX["/api/status"] as object), heartbeat_age: 500, engine_error: "bad key" } }); });
    expect(await screen.findByText(/Your trading engine stopped: bad key/)).toBeTruthy();
  });

  it("manual close no longer requires stopping any engine; it asks for confirmation then POSTs", async () => {
    signedIn(); await screen.findByText("10,250.50"); await goto("positions");
    fireEvent.click((await screen.findAllByRole("button", { name: /close/i }))[0]);
    expect(await screen.findByText("Confirm manual exit")).toBeTruthy();
    expect(screen.queryByText(/Stop the trading engine/)).toBeNull();
    fireEvent.click(await screen.findByText("Confirm PAPER Close"));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/positions/1/close" && c.method === "POST")).toBe(true));
  });

  it("only admins see the Admin page", async () => {
    signedIn(); await screen.findByText("10,250.50");
    expect(screen.queryAllByText("Admin").length).toBe(0);
  });
  it("shows Admin to administrators", async () => {
    ctl.role = "admin"; signedIn(); await screen.findByText("10,250.50");
    expect(screen.getAllByText("Admin").length).toBeGreaterThan(0);
  });
});

describe("trading mode (gear): paper -> live", () => {
  it("opens from the gear and shows the active mode", async () => {
    signedIn(); await openGear();
    expect(screen.getByText("PAPER MODE")).toBeTruthy();
    expect(screen.getByText(/Simulated trading with virtual money/)).toBeTruthy();
  });

  it("without an exchange account the wizard sends the user to connect one", async () => {
    signedIn(); await openGear();
    fireEvent.click(screen.getByText("LIVE").closest("button")!);
    expect(await screen.findByText("Your paper trading record")).toBeTruthy();
    expect(await screen.findByText(/real money needs 10/)).toBeTruthy();
    fireEvent.click(screen.getByText("Continue"));
    expect(await screen.findByText("Connect an exchange account")).toBeTruthy();
  });

  it("server blockers are shown and Go Live stays disabled until every guard is satisfied", async () => {
    ctl.accounts = [ACCT]; ctl.ready = false;
    signedIn(); await openGear();
    fireEvent.click(screen.getByText("LIVE").closest("button")!);
    fireEvent.click(await screen.findByText("Continue"));
    fireEvent.change(await screen.findByPlaceholderText("e.g. 500"), { target: { value: "500" } });
    fireEvent.click(screen.getByText("Check readiness"));
    expect(await screen.findByText(/Complete at least 10 paper trades/)).toBeTruthy();
    expect(screen.getByText(/Fix the items marked/)).toBeTruthy();
    expect(screen.queryByText("Go Live")).toBeTruthy();
    expect((screen.getByText("Go Live") as HTMLButtonElement).disabled).toBe(true);
    expect(calls.some((c) => c.url === "/api/mode" && c.method === "POST")).toBe(false);
  });

  it("when ready: needs password, the exact phrase and the real-money acknowledgement, then switches", async () => {
    ctl.accounts = [ACCT]; ctl.ready = true;
    signedIn(); await openGear();
    fireEvent.click(screen.getByText("LIVE").closest("button")!);
    fireEvent.click(await screen.findByText("Continue"));
    fireEvent.change(await screen.findByPlaceholderText("e.g. 500"), { target: { value: "500" } });
    fireEvent.click(screen.getByText("Check readiness"));
    const go = (await screen.findByText("Go Live")) as HTMLButtonElement;
    expect(go.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Your password"), { target: { value: "Str0ng-Passw0rd!" } });
    fireEvent.change(screen.getByLabelText(/Type exactly/), { target: { value: "enable live trading" } });
    fireEvent.click(screen.getByRole("checkbox", { name: /real money/i }));
    expect(go.disabled).toBe(true);                                         // wrong case of the phrase
    fireEvent.change(screen.getByLabelText(/Type exactly/), { target: { value: "ENABLE LIVE TRADING" } });
    expect(go.disabled).toBe(false);
    fireEvent.click(go);
    await waitFor(() => expect(calls.some((c) => c.url === "/api/mode" && c.method === "POST")).toBe(true));
    const body = JSON.parse(calls.find((c) => c.url === "/api/mode" && c.method === "POST")!.body!);
    expect(body).toMatchObject({ mode: "live", account_id: 5, live_capital_cap: 500, ack_risk: true, password: "Str0ng-Passw0rd!", phrase: "ENABLE LIVE TRADING", confirm: true });
    expect(await screen.findByText(/starts PAUSED/)).toBeTruthy();
  });

  it("switching back to paper only needs a confirmation", async () => {
    ctl.mode = "live"; signedIn(); await screen.findByText("10,250.50");
    fireEvent.click(screen.getByRole("button", { name: "Open trading mode settings" }));
    fireEvent.click((await screen.findByText("PAPER")).closest("button")!);
    fireEvent.click(await screen.findByText("Confirm PAPER"));
    await waitFor(() => expect(JSON.parse(calls.find((c) => c.url === "/api/mode" && c.method === "POST")!.body!)).toMatchObject({ mode: "paper" }));
  });
});

describe("exchange accounts page", () => {
  it("masks the secret, requires attestation + password, and clears the form after saving", async () => {
    signedIn(); await screen.findByText("10,250.50"); await goto("accounts");
    expect(await screen.findByText(/203\.0\.113\.7/)).toBeTruthy();
    const secret = screen.getByLabelText("API secret") as HTMLInputElement;
    expect(secret.type).toBe("password");
    fireEvent.change(screen.getByLabelText("Label"), { target: { value: "My key" } });
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "KEY-ABCDEFGH-1234" } });
    fireEvent.change(secret, { target: { value: "SECRET-VERY-LONG-9999" } });
    fireEvent.change(screen.getByLabelText("Your CryptoQuant password"), { target: { value: "Str0ng-Passw0rd!" } });
    const save = screen.getByText("Verify & save") as HTMLButtonElement;
    expect(save.disabled).toBe(true);                                       // attestation missing
    fireEvent.click(screen.getByRole("checkbox"));
    expect(save.disabled).toBe(false);
    fireEvent.click(save);
    await waitFor(() => expect(calls.some((c) => c.url === "/api/exchange/accounts" && c.method === "POST")).toBe(true));
    await waitFor(() => expect((screen.getByLabelText("API secret") as HTMLInputElement).value).toBe(""));
  });
});
