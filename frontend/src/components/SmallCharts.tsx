import { ISeriesApi, UTCTimestamp } from "lightweight-charts";
import { useEffect, useState } from "react";
import { EquityPoint, Trade } from "../lib/api";
import { ascendingUnique, palette, useChart } from "./useChart";

const T = (n: number) => n as UTCTimestamp;

export function EquityChart({ points, height = 260 }: { points: EquityPoint[]; height?: number }) {
  const { ref, chart, theme } = useChart(height);
  const [series, setSeries] = useState<ISeriesApi<"Area"> | null>(null);
  const p = palette(theme);

  useEffect(() => {
    if (!chart) return;
    const s = chart.addAreaSeries({ lineWidth: 2, priceLineVisible: false });
    setSeries(s);
    return () => setSeries(null);
  }, [chart]);

  useEffect(() => {
    if (!series || !chart) return;
    const up = points.length < 2 || points[points.length - 1].equity >= points[0].equity;
    const c = up ? p.up : p.down;
    series.applyOptions({ lineColor: c, topColor: c + "44", bottomColor: c + "00" });
    series.setData(ascendingUnique(points, (x) => x.ts).map((x) => ({ time: T(x._t), value: x.equity })));
    chart.timeScale().fitContent();
  }, [series, chart, points, p.up, p.down]);

  return (
    <div className="relative">
      <div ref={ref} style={{ height }} className="w-full overflow-hidden rounded-lg" />
      {points.length < 2 && (
        <div className="absolute inset-0 flex items-center justify-center text-sm text-slate-500">
          The equity curve appears after the bot has been running for a few minutes.
        </div>
      )}
    </div>
  );
}

/** Cumulative P&L line + per-trade R-multiple histogram. */
export function TradesChart({ trades, height = 260 }: { trades: Trade[]; height?: number }) {
  const { ref, chart, theme } = useChart(height);
  const [cum, setCum] = useState<ISeriesApi<"Line"> | null>(null);
  const [hist, setHist] = useState<ISeriesApi<"Histogram"> | null>(null);
  const p = palette(theme);

  useEffect(() => {
    if (!chart) return;
    const l = chart.addLineSeries({ lineWidth: 2, priceLineVisible: false, title: "Cum P&L" });
    const h = chart.addHistogramSeries({ priceScaleId: "r", priceLineVisible: false, lastValueVisible: false });
    chart.priceScale("r").applyOptions({ scaleMargins: { top: 0.75, bottom: 0 } });
    setCum(l); setHist(h);
    return () => { setCum(null); setHist(null); };
  }, [chart]);

  useEffect(() => {
    if (!cum || !hist || !chart) return;
    const rows = ascendingUnique(trades, (t) => t.exit_ts);
    let run = 0;
    cum.applyOptions({ color: p.line });
    cum.setData(rows.map((t) => { run += t.pnl; return { time: T(t._t), value: run }; }));
    hist.setData(rows.map((t) => ({ time: T(t._t), value: t.r, color: t.r >= 0 ? p.up : p.down })));
    chart.timeScale().fitContent();
  }, [cum, hist, chart, trades, p.line, p.up, p.down]);

  return (
    <div className="relative">
      <div ref={ref} style={{ height }} className="w-full overflow-hidden rounded-lg" />
      {!trades.length && (
        <div className="absolute inset-0 flex items-center justify-center text-sm text-slate-500">No closed trades yet.</div>
      )}
    </div>
  );
}
