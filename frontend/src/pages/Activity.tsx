import { useState } from "react";
import { Col, DataTable, Panel, SideBadge } from "../components/ui";
import { useDashboard } from "../hooks/dashboard";
import { EventRow, SignalRow } from "../lib/api";
import { fmtTime, price } from "../lib/format";

const actionTone: Record<string, string> = {
  opened: "text-up", rejected: "text-amber-500", skipped: "text-slate-400", error: "text-down", failed: "text-down",
};

export function Activity() {
  const { signals, events } = useDashboard();
  const [level, setLevel] = useState("all");
  const ev = events.filter((e) => level === "all" || (level === "problems" ? ["warn", "error", "critical"].includes(e.level) : e.level === level));

  const sigCols: Col<SignalRow>[] = [
    { header: "Time", cell: (s) => fmtTime(s.ts) },
    { header: "Symbol", cell: (s) => <b>{s.symbol}</b> },
    { header: "Side", cell: (s) => <SideBadge side={s.side} /> },
    { header: "Entry", right: true, cell: (s) => price(s.entry) },
    { header: "Stop", right: true, cell: (s) => price(s.stop), cls: () => "text-down" },
    { header: "Target", right: true, cell: (s) => price(s.tp), cls: () => "text-up" },
    { header: "Action", cell: (s) => s.action, cls: (s) => actionTone[s.action] ?? "" },
    { header: "Note", cell: (s) => <span className="block max-w-[16rem] truncate" title={s.reason}>{s.reason}</span> },
  ];
  const evCols: Col<EventRow>[] = [
    { header: "Time", cell: (e) => fmtTime(e.ts) },
    { header: "Level", cell: (e) => e.level, cls: (e) => (e.level === "critical" || e.level === "error" ? "text-down" : e.level === "warn" ? "text-amber-500" : "") },
    { header: "Event", cell: (e) => e.kind },
    { header: "Message", cell: (e) => <span className="block max-w-[34rem] truncate" title={e.message}>{e.message}</span> },
  ];
  return (
    <div className="space-y-4">
      <Panel title="Signals"><DataTable rows={signals} cols={sigCols} rowKey={(s) => s.id} pageSize={10} empty="No signals yet." /></Panel>
      <Panel title="Events and alerts" right={
        <div className="flex gap-1">
          {["all", "problems", "info"].map((l) => <button key={l} className={`chip ${level === l ? "chip-on" : ""}`} onClick={() => setLevel(l)}>{l}</button>)}
        </div>}>
        <DataTable rows={ev} cols={evCols} rowKey={(e) => e.id} pageSize={15} empty="Nothing here." />
      </Panel>
    </div>
  );
}
