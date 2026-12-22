import { ReactNode, useEffect, useState } from "react";
import { Controls } from "./components/Controls";
import { AuthScreen } from "./components/AuthScreen";
import { Alert, Dot, ModeBadge, StateBadge } from "./components/ui";
import { DashboardProvider, useDashboard } from "./hooks/dashboard";
import { LiveProvider, useLive } from "./hooks/live";
import { useTheme } from "./hooks/theme";
import { api, clearToken, getToken, User } from "./lib/api";
import { Accounts } from "./pages/Accounts";
import { Activity } from "./pages/Activity";
import { Admin } from "./pages/Admin";
import { Settings } from "./pages/Settings";
import { Market } from "./pages/Market";
import { Overview } from "./pages/Overview";
import { Positions } from "./pages/Positions";
import { Risk } from "./pages/Risk";
import { Trades } from "./pages/Trades";
import { TradingModeSettings } from "./components/TradingModeSettings";

const ICON: Record<string, string> = {
  overview: "M3 13h8V3H3v10zm0 8h8v-6H3v6zm10 0h8V11h-8v10zm0-18v6h8V3h-8z",
  market: "M3 17l6-6 4 4 8-8M14 7h7v7",
  positions: "M4 6h16M4 12h16M4 18h10",
  trades: "M7 16V4m0 0L3 8m4-4l4 4M17 8v12m0 0l4-4m-4 4l-4-4",
  activity: "M12 8v4l3 2m6-2a9 9 0 11-18 0 9 9 0 0118 0z",
  risk: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6l8-3z",
  accounts: "M3 7h18v10H3zM3 11h18M7 15h3",
  settings: "M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0M14 4v4M8 10v4M16 16v4",
  admin: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6l8-3zM9 12l2 2 4-4",
};
const PAGES = [
  ["overview", "Overview"], ["market", "Market"], ["positions", "Positions"],
  ["trades", "Trades"], ["activity", "Activity"], ["risk", "Risk & Control"],
  ["accounts", "Exchange Accounts"], ["settings", "Settings"], ["admin", "Admin"],
] as const;
type PageId = (typeof PAGES)[number][0];

const Icon = ({ id }: { id: string }) => (
  <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
    <path d={ICON[id.split("-")[0]] ?? ICON.overview} />
  </svg>
);

const readHash = (): PageId => {
  const h = window.location.hash.replace("#", "") as PageId;
  return PAGES.some(([id]) => id === h) ? h : "overview";
};

function Shell({ user }: { user: User }) {
  const { status, apiOk, error, stream } = useDashboard();
  const { status: ws } = useLive();
  const { theme, toggle } = useTheme();
  const [page, setPage] = useState<PageId>(readHash());
  const [menu, setMenu] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);

  useEffect(() => {
    const on = () => setPage(readHash());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  const go = (p: string) => { window.location.hash = p; setMenu(false); };

  const stale = status?.heartbeat_age == null || status.heartbeat_age > 90;
  const state = stale ? "offline" : (status?.state ?? "offline");
  const pages = PAGES.filter(([id]) => id !== "admin" || user.role === "admin");
  const title = PAGES.find(([id]) => id === page)?.[1];

  const body: Record<PageId, ReactNode> = {
    overview: <Overview go={go} />, market: <Market />, positions: <Positions />,
    trades: <Trades />, activity: <Activity />, risk: <Risk />,
    accounts: <Accounts />, settings: <Settings />, admin: user.role === "admin" ? <Admin /> : <Overview go={go} />,
  };

  const nav = (
    <nav className="flex flex-col gap-1">
      {pages.map(([id, label]) => (
        <button key={id} onClick={() => go(id)}
          className={`flex items-center gap-3 rounded-lg px-3 py-2 text-left text-sm font-medium transition ${page === id
            ? "bg-sky-500/15 text-sky-600 dark:text-sky-400" : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-ink-700"}`}>
          <Icon id={id} />{label}
        </button>
      ))}
    </nav>
  );

  return (
    <div className="min-h-screen lg:flex">
      <aside className="hidden w-56 shrink-0 border-r border-slate-200 bg-white p-4 dark:border-ink-600/60 dark:bg-ink-900 lg:block">
        <div className="mb-6 px-2 text-lg font-bold tracking-tight">CryptoQuant <span className="text-sky-500">AI</span></div>
        {nav}
        <div className="mt-6 px-2 text-[11px] leading-relaxed text-slate-500">
          {user.email}<br />Feed: {status?.feed?.mode === "ws" ? "WebSocket" : status?.feed ? "REST fallback" : "…"}
        </div>
      </aside>

      {menu && (
        <div className="fixed inset-0 z-40 bg-black/50 lg:hidden" onClick={() => setMenu(false)}>
          <aside className="h-full w-64 bg-white p-4 dark:bg-ink-900" onClick={(e) => e.stopPropagation()}>
            <div className="mb-6 px-2 text-lg font-bold">CryptoQuant <span className="text-sky-500">AI</span></div>{nav}
          </aside>
        </div>
      )}

      <div className="min-w-0 flex-1">
        <header className="sticky top-0 z-30 flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-slate-100/90 px-4 py-3 backdrop-blur dark:border-ink-600/60 dark:bg-ink-950/90">
          <div className="flex items-center gap-3">
            <button className="btn !px-2 lg:hidden" onClick={() => setMenu(true)} aria-label="Menu">☰</button>
            <h1 className="text-lg font-semibold">{title}</h1>
            <button onClick={() => setSettingsOpen(true)} title="Change trading mode" aria-label="Trading mode"><ModeBadge label={status?.label} /></button>
            <StateBadge state={state} />
          </div>
          <div className="flex flex-wrap items-center gap-4">
            <Dot ok={apiOk && !stale ? true : apiOk ? "warn" : false} label="Engine"
              title={stale ? "Your trading engine has no heartbeat" : "Your trading engine is running"} />
            <Dot ok={stream === "open" ? true : "warn"} label="Bot stream"
              title={stream === "open" ? "Live push from the bot API" : "Push channel down: refreshing by polling every 4s"} />
            <Dot ok={status?.feed ? (!status.feed.healthy ? false : status.feed.mode === "ws" ? true : "warn") : "warn"} label="Bot data"
              title={status?.feed ? `Bot market data: ${status.feed.mode}${status.feed.healthy ? "" : " (STALE: entries paused)"}` : "No feed information yet"} />
            <Dot ok={ws === "open" ? true : ws === "connecting" ? "warn" : false} label="Delta feed" title={`Browser WebSocket ${ws}`} />
            <div className="hidden md:block"><Controls /></div>
            <button className="btn !px-2" onClick={() => setSettingsOpen(true)} title="Trading mode settings" aria-label="Open trading mode settings">
              <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M12 8.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7Z" />
                <path d="m19.4 15 .1.1a1.7 1.7 0 0 1-2.4 2.4l-.1-.1a1.7 1.7 0 0 0-2.9 1.2v.2a1.7 1.7 0 0 1-3.4 0v-.2a1.7 1.7 0 0 0-2.9-1.2l-.1.1a1.7 1.7 0 0 1-2.4-2.4l.1-.1a1.7 1.7 0 0 0-1.2-2.9H4a1.7 1.7 0 0 1 0-3.4h.2a1.7 1.7 0 0 0 1.2-2.9l-.1-.1a1.7 1.7 0 0 1 2.4-2.4l.1.1a1.7 1.7 0 0 0 2.9-1.2V2a1.7 1.7 0 0 1 3.4 0v.2a1.7 1.7 0 0 0 2.9 1.2l.1-.1a1.7 1.7 0 0 1 2.4 2.4l-.1.1a1.7 1.7 0 0 0 1.2 2.9h.2a1.7 1.7 0 0 1 0 3.4h-.2a1.7 1.7 0 0 0-1.2 2.9Z" transform="translate(0 1) scale(.92)" />
              </svg>
            </button>
            <button className="btn !px-2" onClick={toggle} title="Toggle theme">{theme === "dark" ? "☀" : "☾"}</button>
            <button className="btn" onClick={() => { clearToken(); window.dispatchEvent(new Event("cq-auth-lost")); }}>Sign out</button>
          </div>
        </header>

        <main className="space-y-4 p-4">
          {!apiOk && <Alert>{error || "Cannot reach the bot API."}</Alert>}
          {apiOk && stale && (
            <Alert kind="warn">
              {status?.engine_error ? `Your trading engine stopped: ${status.engine_error}` : "Your trading engine is starting or temporarily unavailable."}
              It restarts automatically. Live positions keep their exchange-side stop-loss either way.
            </Alert>
          )}
          {apiOk && !stale && status?.feed && !status.feed.healthy && (
            <Alert>Bot market data is stale. New entries are paused automatically until the feed recovers; open positions keep their stops.</Alert>
          )}
          {apiOk && !stale && status?.feed?.healthy && status.feed.mode !== "ws" && (
            <Alert kind="warn">
              Bot is on {status.feed.mode === "rest" ? "REST polling (WebSocket disabled)" : "REST fallback (WebSocket down)"}: still trading on closed candles, with slower prices.
            </Alert>
          )}
          {body[page]}
          <div className="md:hidden"><Controls /></div>
        </main>
      </div>
      <TradingModeSettings open={settingsOpen} onClose={() => setSettingsOpen(false)} onNavigate={go} />
    </div>
  );
}

export default function App() {
  const [authed, setAuthed] = useState<boolean>(!!getToken());
  const [user, setUser] = useState<User | null>(null);
  useEffect(() => {
    const lost = () => { setAuthed(false); setUser(null); };
    window.addEventListener("cq-auth-lost", lost);
    return () => window.removeEventListener("cq-auth-lost", lost);
  }, []);
  useEffect(() => {
    if (!authed) return;
    api.me().then(setUser).catch(() => undefined);
  }, [authed]);
  if (!authed) return <AuthScreen onDone={() => setAuthed(true)} />;
  if (!user) return <div className="flex min-h-screen items-center justify-center text-sm text-slate-500">Loading…</div>;
  return (
    <DashboardProvider>
      <LiveProvider>
        <Shell user={user} />
      </LiveProvider>
    </DashboardProvider>
  );
}
