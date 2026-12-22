import {
  IPriceLine, ISeriesApi, SeriesMarker, Time, UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useRef, useState } from "react";
import { useLive } from "../hooks/live";
import { Position, SignalRow, Trade } from "../lib/api";
import { TF_SECONDS } from "../lib/config";
import { fetchCandles } from "../lib/deltaRest";
import { Candle } from "../lib/deltaSocket";
import { palette, useChart } from "./useChart";

interface Props {
  symbol: string;
  tf: string;
  positions: Position[];
  trades: Trade[];
  signals: SignalRow[];
  showMarkers: boolean;
  height?: number;
}

const T = (n: number) => n as UTCTimestamp;

export function CandleChart({ symbol, tf, positions, trades, signals, showMarkers, height = 460 }: Props) {
  const { socket } = useLive();
  const { ref, chart, theme } = useChart(height);
  const [candles, setCandles] = useState<ISeriesApi<"Candlestick"> | null>(null);
  const [volume, setVolume] = useState<ISeriesApi<"Histogram"> | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [note, setNote] = useState("");
  const lastTime = useRef(0);
  const firstTime = useRef(0);
  const lines = useRef<IPriceLine[]>([]);
  const p = palette(theme);

  // create series once per chart
  useEffect(() => {
    if (!chart) return;
    const cs = chart.addCandlestickSeries({ borderVisible: false });
    const vs = chart.addHistogramSeries({ priceFormat: { type: "volume" }, priceScaleId: "vol", lastValueVisible: false, priceLineVisible: false });
    chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    setCandles(cs); setVolume(vs);
    return () => { setCandles(null); setVolume(null); };
  }, [chart]);

  useEffect(() => {
    candles?.applyOptions({ upColor: p.up, downColor: p.down, wickUpColor: p.up, wickDownColor: p.down });
  }, [candles, p.up, p.down]);

  // history (Delta REST)
  useEffect(() => {
    if (!candles || !volume) return;
    let cancelled = false;
    setLoaded(false); setNote("Loading candles…");
    fetchCandles(symbol, tf, 500)
      .then((data) => {
        if (cancelled) return;
        candles.setData(data.map((c) => ({ time: T(c.time), open: c.open, high: c.high, low: c.low, close: c.close })));
        volume.setData(data.map((c) => ({ time: T(c.time), value: c.volume, color: (c.close >= c.open ? p.up : p.down) + "66" })));
        lastTime.current = data.length ? data[data.length - 1].time : 0;
        firstTime.current = data.length ? data[0].time : 0;
        chart?.timeScale().fitContent();
        setNote(data.length ? "" : "No candle history returned. Showing live candles only.");
        setLoaded(true);
      })
      .catch((e: Error) => {
        if (cancelled) return;
        lastTime.current = 0; firstTime.current = 0;
        setNote(`Candle history unavailable (${e.message}). Live candles will build as they arrive. Use "npm run dev" to avoid browser CORS limits.`);
        setLoaded(true);
      });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [candles, volume, symbol, tf]);

  // live candles (Delta WebSocket)
  useEffect(() => {
    if (!candles || !volume || !loaded) return;
    return socket.onCandle((sym: string, ctf: string, c: Candle) => {
      if (sym !== symbol || ctf !== tf || c.time < lastTime.current) return;
      lastTime.current = c.time;
      if (!firstTime.current) firstTime.current = c.time;
      candles.update({ time: T(c.time), open: c.open, high: c.high, low: c.low, close: c.close });
      volume.update({ time: T(c.time), value: c.volume, color: (c.close >= c.open ? p.up : p.down) + "66" });
    });
  }, [socket, candles, volume, loaded, symbol, tf, p.up, p.down]);

  // entry / stop / target / liquidation lines for open positions
  useEffect(() => {
    if (!candles) return;
    lines.current.forEach((l) => candles.removePriceLine(l));
    lines.current = [];
    for (const pos of positions.filter((x) => x.symbol === symbol)) {
      const mk = (price: number, color: string, title: string, style: number) =>
        lines.current.push(candles.createPriceLine({ price, color, title, lineWidth: 1, lineStyle: style, axisLabelVisible: true }));
      mk(pos.entry, "#38bdf8", `${pos.side} entry`, 0);
      mk(pos.stop, "#ef5350", "Stop", 2);
      mk(pos.tp, "#26c281", "Target", 2);
      if (pos.liq) mk(pos.liq, "#f59e0b", "Liq", 3);
    }
  }, [candles, positions, symbol]);

  // trade / entry markers
  useEffect(() => {
    if (!candles) return;
    const step = TF_SECONDS[tf] ?? 900;
    const bar = (ts: number) => Math.floor(ts / step) * step;
    const ms: SeriesMarker<Time>[] = [];
    if (showMarkers && loaded) {
      const ok = (t: number) => t >= firstTime.current && firstTime.current > 0;
      for (const t of trades.filter((x) => x.symbol === symbol)) {
        if (ok(bar(t.entry_ts))) ms.push({
          time: T(bar(t.entry_ts)), position: t.side === "LONG" ? "belowBar" : "aboveBar",
          shape: t.side === "LONG" ? "arrowUp" : "arrowDown", color: "#38bdf8", text: t.side === "LONG" ? "L" : "S",
        });
        if (ok(bar(t.exit_ts))) ms.push({
          time: T(bar(t.exit_ts)), position: t.side === "LONG" ? "aboveBar" : "belowBar", shape: "circle",
          color: t.pnl >= 0 ? "#26c281" : "#ef5350", text: `${t.r >= 0 ? "+" : ""}${t.r.toFixed(1)}R`,
        });
      }
      for (const s of signals.filter((x) => x.symbol === symbol && x.timeframe === tf && x.action !== "opened")) {
        if (ok(bar(s.ts))) ms.push({ time: T(bar(s.ts)), position: "inBar", shape: "square", color: "#f59e0b", text: s.action });
      }
    }
    ms.sort((a, b) => (a.time as number) - (b.time as number));
    candles.setMarkers(ms);
  }, [candles, trades, signals, symbol, tf, showMarkers, loaded]);

  return (
    <div className="relative">
      <div ref={ref} style={{ height }} className="w-full overflow-hidden rounded-lg" />
      {note && <div className="absolute left-3 top-3 max-w-[80%] rounded-md bg-slate-900/80 px-3 py-1.5 text-xs text-slate-200">{note}</div>}
    </div>
  );
}
