import { useMemo, useState } from "react";
import { TradesChart } from "../components/SmallCharts";
import { Col, DataTable, Kpi, Panel, SideBadge } from "../components/ui";
import { useDashboard } from "../hooks/dashboard";
import { Trade } from "../lib/api";
import { fmtTime, num, pct, price, signed, tone } from "../lib/format";

export function Trades() {
  const { trades, stats } = useDashboard();
  const [symbol, setSymbol] = useState("all");
  const [side, setSide] = useState("all");
  const [result, setResult] = useState("all");

  const symbols = useMemo(() => [...new Set(trades.map((t) => t.symbol))], [trades]);
  const rows = useMemo(() => trades.filter((t) =>
    (symbol === "all" || t.symbol === symbol) && (side === "all" || t.side === side) &&
    (result === "all" || (result === "win" ? t.pnl > 0 : t.pnl <= 0))), [trades, symbol, side, result]);
  const fees = trades.reduce((a, t) => a + t.fees, 0);

  const cols: Col<Trade>[] = [
    { header: "Closed", cell: (t) => fmtTime(t.exit_ts) },
    { header: "Symbol", cell: (t) => <b>{t.symbol}</b> },
    { header: "Side", cell: (t) => <SideBadge side={t.side} /> },
    { header: "Entry", right: true, cell: (t) => price(t.entry) },
    { header: "Exit", right: true, cell: (t) => price(t.exit) },
    { header: "Why", cell: (t) => t.reason + (t.estimated ? "*" : "") },
    { header: "Fees", right: true, cell: (t) => num(t.fees) },
    { header: "R", right: true, cell: (t) => signed(t.r), cls: (t) => tone(t.r) },
    { header: "P&L", right: true, cell: (t) => signed(t.pnl), cls: (t) => tone(t.pnl) },
  ];

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
        <Kpi label="Trades" value={stats?.trades ?? 0} />
        <Kpi label="Win rate" value={pct(stats?.win_rate)} />
        <Kpi label="Profit factor" value={num(stats?.profit_factor)} />
        <Kpi label="Avg R" value={signed(stats?.avg_r)} tone={tone(stats?.avg_r)} />
        <Kpi label="Total P&L" value={signed(stats?.total_pnl)} tone={tone(stats?.total_pnl)} />
        <Kpi label="Best / worst" value={`${num(stats?.best)} / ${num(stats?.worst)}`} />
        <Kpi label="Fees paid" value={num(fees)} />
      </div>
      <Panel title="Cumulative P&L and R per trade"><TradesChart trades={trades} /></Panel>
      <Panel title="Trade history" right={
        <div className="flex flex-wrap gap-2">
          <select className="input !py-1" value={symbol} onChange={(e) => setSymbol(e.target.value)}>
            <option value="all">All symbols</option>{symbols.map((s) => <option key={s}>{s}</option>)}
          </select>
          <select className="input !py-1" value={side} onChange={(e) => setSide(e.target.value)}>
            <option value="all">Long &amp; short</option><option value="LONG">Long</option><option value="SHORT">Short</option>
          </select>
          <select className="input !py-1" value={result} onChange={(e) => setResult(e.target.value)}>
            <option value="all">Wins &amp; losses</option><option value="win">Wins</option><option value="loss">Losses</option>
          </select>
        </div>}>
        <DataTable rows={rows} cols={cols} rowKey={(t) => t.id} pageSize={15} empty="No closed trades match." />
        <p className="mt-2 text-xs text-slate-500">* P&amp;L estimated from price when exchange fills were unavailable (funding not included).</p>
      </Panel>
    </div>
  );
}
