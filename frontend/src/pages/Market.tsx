import { useState } from "react";
import { CandleChart } from "../components/CandleChart";
import { PriceStrip } from "../components/PriceStrip";
import { Col, DataTable, Panel, SideBadge } from "../components/ui";
import { PositionsTable } from "../components/PositionsTable";
import { useDashboard } from "../hooks/dashboard";
import { useLive } from "../hooks/live";
import { SignalRow } from "../lib/api";
import { TIMEFRAMES } from "../lib/config";
import { fmtTime, price } from "../lib/format";

export function Market() {
  const { config, status, positions, trades, signals } = useDashboard();
  const { setTimeframe, status: ws, priceOf } = useLive();
  const symbols = config?.symbols ?? status?.symbols ?? [];
  const [symbol, setSymbol] = useState<string>("");
  const [tf, setTf] = useState<string>(config?.timeframe ?? "15m");
  const [markers, setMarkers] = useState(true);
  const sym = symbol || symbols[0] || "";

  const pickTf = (t: string) => { setTf(t); setTimeframe(t); };
  const sigCols: Col<SignalRow>[] = [
    { header: "Time", cell: (s) => fmtTime(s.ts) },
    { header: "Side", cell: (s) => <SideBadge side={s.side} /> },
    { header: "Entry", right: true, cell: (s) => price(s.entry) },
    { header: "Action", cell: (s) => s.action },
  ];

  if (!sym) return <Panel><div className="py-10 text-center text-slate-500">Waiting for the bot configuration…</div></Panel>;

  return (
    <div className="space-y-4">
      <PriceStrip symbols={symbols} active={sym} onPick={setSymbol} />
      <Panel
        title={`${sym} · ${tf}`}
        right={
          <div className="flex flex-wrap items-center gap-1">
            {TIMEFRAMES.map((t) => <button key={t} className={`chip ${tf === t ? "chip-on" : ""}`} onClick={() => pickTf(t)}>{t}</button>)}
            <span className="mx-1 h-4 w-px bg-slate-300 dark:bg-ink-600" />
            <button className={`chip ${markers ? "chip-on" : ""}`} onClick={() => setMarkers(!markers)}>Trade markers</button>
            <span className={`ml-2 text-xs ${ws === "open" ? "text-emerald-500" : "text-amber-500"}`}>
              {ws === "open" ? `● live ${price(priceOf(sym))}` : `● feed ${ws}`}
            </span>
          </div>
        }>
        <CandleChart symbol={sym} tf={tf} positions={positions} trades={trades} signals={signals} showMarkers={markers} />
        <p className="mt-2 text-xs text-slate-500">
          Lines show open-position entry (blue), stop (red), target (green) and liquidation (amber). Candles stream live from Delta Exchange India.
        </p>
      </Panel>
      <div className="grid gap-4 lg:grid-cols-2">
        <Panel title={`${sym} position`}><PositionsTable rows={positions.filter((p) => p.symbol === sym)} /></Panel>
        <Panel title={`${sym} recent signals`}>
          <DataTable rows={signals.filter((s) => s.symbol === sym).slice(0, 6)} cols={sigCols} rowKey={(s) => s.id} empty="No signals for this symbol yet." />
        </Panel>
      </div>
    </div>
  );
}
