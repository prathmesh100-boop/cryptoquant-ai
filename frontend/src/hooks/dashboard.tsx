import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import {
  api, AuthError, BotConfig, EventRow, Position, SignalRow, Stats, Status, Trade,
} from "../lib/api";
import { BotSocket } from "../lib/botSocket";
import type { SocketStatus } from "../lib/deltaSocket";

interface DashboardData {
  status: Status | null;
  positions: Position[];
  trades: Trade[];
  signals: SignalRow[];
  events: EventRow[];
  stats: Stats | null;
  config: BotConfig | null;
  apiOk: boolean;
  stream: SocketStatus;
  error: string;
  lastUpdate: number;
  refresh: () => Promise<void>;
}

const Ctx = createContext<DashboardData | null>(null);
export const useDashboard = (): DashboardData => {
  const c = useContext(Ctx);
  if (!c) throw new Error("useDashboard outside provider");
  return c;
};

const POLL_FAST_MS = 4000;   // while the push channel is down
const POLL_SLOW_MS = 30000;  // safety refresh while the push channel is healthy

export function DashboardProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [positions, setPositions] = useState<Position[]>([]);
  const [trades, setTrades] = useState<Trade[]>([]);
  const [signals, setSignals] = useState<SignalRow[]>([]);
  const [events, setEvents] = useState<EventRow[]>([]);
  const [stats, setStats] = useState<Stats | null>(null);
  const [config, setConfig] = useState<BotConfig | null>(null);
  const [apiOk, setApiOk] = useState(true);
  const [error, setError] = useState("");
  const [lastUpdate, setLastUpdate] = useState(0);
  const [stream, setStream] = useState<SocketStatus>("closed");
  const busy = useRef(false);

  const refresh = useCallback(async () => {
    if (busy.current) return;
    busy.current = true;
    try {
      const [s, p, t, g, e, st, cfg] = await Promise.allSettled([
        api.status(), api.positions(), api.trades(), api.signals(), api.events(), api.stats(), api.config(),
      ]);
      const authFail = [s, p, t, g, e, st, cfg].find((r) => r.status === "rejected" && r.reason instanceof AuthError);
      if (authFail) return;
      if (s.status === "fulfilled") setStatus(s.value);
      if (p.status === "fulfilled") setPositions(p.value);
      if (t.status === "fulfilled") setTrades(t.value);
      if (g.status === "fulfilled") setSignals(g.value);
      if (e.status === "fulfilled") setEvents(e.value);
      if (st.status === "fulfilled") setStats(st.value);
      if (cfg.status === "fulfilled") setConfig(cfg.value);
      const failed = [s, p, t, g, e, st, cfg].find((r) => r.status === "rejected") as PromiseRejectedResult | undefined;
      setApiOk(!failed);
      setError(failed ? `Cannot reach the bot API (${String(failed.reason?.message ?? failed.reason)})` : "");
      if (!failed) setLastUpdate(Date.now());
    } finally {
      busy.current = false;
    }
  }, []);

  // push channel (WebSocket) from the bot API
  useEffect(() => {
    api.config().then(setConfig).catch(() => undefined);
    const sock = new BotSocket();
    const offS = sock.onStatus(setStream);
    const offM = sock.onMessage(({ topic, data }) => {
      switch (topic) {
        case "status": setStatus(data as Status); break;
        case "positions": setPositions(data as Position[]); break;
        case "trades": setTrades(data as Trade[]); break;
        case "signals": setSignals(data as SignalRow[]); break;
        case "events": setEvents(data as EventRow[]); break;
        case "stats": setStats(data as Stats); break;
        default: return;
      }
      setApiOk(true); setError(""); setLastUpdate(Date.now());
    });
    sock.start();
    return () => { offS(); offM(); sock.stop(); };
  }, []);

  // REST polling: the fallback when the socket is down, and a slow consistency check when it is up
  useEffect(() => {
    void refresh();
    const t = window.setInterval(() => void refresh(), stream === "open" ? POLL_SLOW_MS : POLL_FAST_MS);
    return () => window.clearInterval(t);
  }, [refresh, stream]);

  const value = useMemo(
    () => ({ status, positions, trades, signals, events, stats, config, apiOk, stream, error, lastUpdate, refresh }),
    [status, positions, trades, signals, events, stats, config, apiOk, stream, error, lastUpdate, refresh],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
