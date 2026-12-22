import { useEffect, useState } from "react";
import { EquityChart } from "../components/SmallCharts";
import { PositionsTable, livePnl } from "../components/PositionsTable";
import { PriceStrip } from "../components/PriceStrip";
import { Alert, Kpi, Panel, Col, DataTable } from "../components/ui";
import { useDashboard } from "../hooks/dashboard";
import { useLive } from "../hooks/live";
import { api, EquityPoint, EventRow } from "../lib/api";
import { fmtTime, num, pct, signed, tone } from "../lib/format";

const RANGES = [["24h", 24], ["7d", 168], ["30d", 720]] as const;

export function Overview({ go }: { go: (p: string) => void }) {
  const { status, positions, stats, events, apiOk } = useDashboard();
  const { priceOf } = useLive();
  const [hours, setHours] = useState<number>(168);
  const [eq, setEq] = useState<EquityPoint[]>([]);

  useEffect(() => {
    let live = true;
    const load = () => api.equity(hours).then((d) => live && setEq(d)).catch(() => undefined);
    void load();
    const t = window.setInterval(load, 20_000);
    return () => { live = false; window.clearInterval(t); };
  }, [hours]);

  const unreal = positions.reduce((a, p) => a + (livePnl(p, priceOf(p.symbol)) ?? 0), 0);
  const dayStart = status?.equity != null && status.day_pnl != null ? status.equity - status.day_pnl : 0;
  const evCols: Col<EventRow>[] = [
    { header: "Time", cell: (e) => fmtTime(e.ts) },
    { header: "Level", cell: (e) => e.level, cls: (e) => (e.level === "critical" || e.level === "error" ? "text-down" : e.level === "warn" ? "text-amber-500" : "") },
    { header: "Message", cell: (e) => <span className="block max-w-[28rem] truncate" title={e.message}>{e.message}</span> },
  ];

  return (
    <div className="space-y-4">
      {status?.platform_halt && status.mode === "live" && <Alert kind="warn">Live entries are paused platform-wide by the operator. Open positions keep their stops.</Alert>}
      {status?.state === "halted" && <Alert>Bot halted: {status.halt_reason || "unknown reason"}. Fix the cause, then press Resume.</Alert>}
      {!apiOk && <Alert>Cannot reach the server. Check your connection; the page retries automatically.</Alert>}

      <PriceStrip symbols={status?.symbols ?? []} onPick={() => go("market")} />

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-5">
        <Kpi label="Equity" value={num(status?.equity)} sub={status?.peak ? `peak ${num(status.peak)}` : undefined} />
        <Kpi label="Today P&L" value={signed(status?.day_pnl)} tone={tone(status?.day_pnl)}
          sub={dayStart > 0 && status?.day_pnl != null ? pct(status.day_pnl / dayStart, 2) : undefined} />
        <Kpi label="Live unrealized" value={signed(unreal)} tone={tone(unreal)} sub={`${positions.length} open`} />
        <Kpi label="Drawdown" value={pct(status?.drawdown, 2)} tone={tone(status?.drawdown)} sub="from peak equity" />
        <Kpi label="Risk at stake" value={pct(status?.risk_exposure, 2)} sub="sum of stop distances" />
        <Kpi label="Win rate" value={pct(stats?.win_rate)} sub={`${stats?.trades ?? 0} closed trades`} />
        <Kpi label="Profit factor" value={num(stats?.profit_factor)} />
        <Kpi label="Avg R" value={signed(stats?.avg_r)} tone={tone(stats?.avg_r)} />
        <Kpi label="Total P&L" value={signed(stats?.total_pnl)} tone={tone(stats?.total_pnl)} />
        <Kpi label="Best / worst" value={`${num(stats?.best)} / ${num(stats?.worst)}`} />
      </div>

      <Panel title="Equity" right={
        <div className="flex gap-1">
          {RANGES.map(([l, h]) => <button key={l} className={`chip ${hours === h ? "chip-on" : ""}`} onClick={() => setHours(h)}>{l}</button>)}
        </div>}>
        <EquityChart points={eq} />
      </Panel>

      <Panel title="Open positions" right={<button className="chip" onClick={() => go("positions")}>Details →</button>}>
        <PositionsTable rows={positions} />
      </Panel>

      <Panel title="Recent events" right={<button className="chip" onClick={() => go("activity")}>All →</button>}>
        <DataTable rows={events.slice(0, 6)} cols={evCols} rowKey={(e) => e.id} empty="No events yet." />
      </Panel>
    </div>
  );
}
