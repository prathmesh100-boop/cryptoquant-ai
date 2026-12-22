import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { feed, setFeed } from "../lib/config";
import { DeltaSocket, SocketStatus } from "../lib/deltaSocket";
import { useDashboard } from "./dashboard";

export interface LivePrice { price: number; mark?: number; dir: 1 | -1 | 0; ts: number }

interface LiveData {
  socket: DeltaSocket;
  status: SocketStatus;
  prices: Record<string, LivePrice>;
  setTimeframe: (tf: string) => void;
  /** Best available price for a symbol: live WebSocket first, then the bot's last price. */
  priceOf: (symbol: string) => number | null;
}

const Ctx = createContext<LiveData | null>(null);
export const useLive = (): LiveData => {
  const c = useContext(Ctx);
  if (!c) throw new Error("useLive outside provider");
  return c;
};

export function LiveProvider({ children }: { children: ReactNode }) {
  const { config, status: bot } = useDashboard();
  const wsUrl = bot?.feed_urls?.ws ?? feed.ws;
  const socket = useMemo(() => { setFeed(bot?.feed_urls); return new DeltaSocket(wsUrl); }, [wsUrl]);
  const [status, setStatus] = useState<SocketStatus>("closed");
  const [prices, setPrices] = useState<Record<string, LivePrice>>({});
  const [tf, setTf] = useState<string>("15m");
  const buffer = useRef<Record<string, LivePrice>>({});
  const tfTouched = useRef(false);

  const symbols = config?.symbols ?? bot?.symbols ?? [];
  const symKey = symbols.join(",");

  useEffect(() => {
    socket.start();
    const offS = socket.onStatus(setStatus);
    const offT = socket.onTick((t) => {
      const prev = buffer.current[t.symbol];
      const p = t.mark ?? t.last;
      if (p == null) return;
      buffer.current[t.symbol] = {
        price: p, mark: t.mark, ts: t.ts,
        dir: prev ? (p > prev.price ? 1 : p < prev.price ? -1 : 0) : 0,
      };
    });
    const flush = window.setInterval(() => setPrices({ ...buffer.current }), 400);   // throttle re-renders
    return () => { offS(); offT(); window.clearInterval(flush); socket.stop(); };
  }, [socket]);

  useEffect(() => {
    if (!tfTouched.current && (config?.timeframe ?? bot?.timeframe)) setTf((config?.timeframe ?? bot?.timeframe) as string);
  }, [config?.timeframe, bot?.timeframe]);

  useEffect(() => { if (symKey) socket.configure(symKey.split(","), tf); }, [socket, symKey, tf]);

  const setTimeframe = useCallback((next: string) => { tfTouched.current = true; setTf(next); }, []);
  const priceOf = useCallback(
    (symbol: string) => prices[symbol]?.price ?? bot?.prices?.[symbol] ?? null,
    [prices, bot?.prices],
  );

  const value = useMemo(() => ({ socket, status, prices, setTimeframe, priceOf }), [socket, status, prices, setTimeframe, priceOf]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
