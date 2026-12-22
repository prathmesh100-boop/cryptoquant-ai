import { useLive } from "../hooks/live";
import { Position } from "../lib/api";
import { ago, num, pct, price, signed, sign, tone } from "../lib/format";
import { Col, DataTable, SideBadge } from "./ui";

/** Unrealized P&L recomputed from the live WebSocket price (falls back to the bot's last price). */
export function livePnl(p: Position, px: number | null): number | null {
  if (px == null) return p.unrealized;
  return sign(p.side) * (px - p.entry) * p.units;
}

export function PositionsTable({ rows, full = false, onClose }: { rows: Position[]; full?: boolean; onClose?: (position: Position) => void }) {
  const { priceOf } = useLive();
  const cols: Col<Position>[] = [
    { header: "Symbol", cell: (r) => <b>{r.symbol}</b> },
    { header: "Side", cell: (r) => <SideBadge side={r.side} /> },
    { header: "Size", right: true, cell: (r) => r.contracts },
    { header: "Entry", right: true, cell: (r) => price(r.entry) },
    { header: "Mark", right: true, cell: (r) => price(priceOf(r.symbol)) },
    { header: "Stop", right: true, cell: (r) => price(r.stop), cls: () => "text-down" },
    { header: "Target", right: true, cell: (r) => price(r.tp), cls: () => "text-up" },
    {
      header: "Unrealized", right: true,
      cell: (r) => signed(livePnl(r, priceOf(r.symbol))),
      cls: (r) => tone(livePnl(r, priceOf(r.symbol))),
    },
    {
      header: "R", right: true,
      cell: (r) => { const v = livePnl(r, priceOf(r.symbol)); return v == null || !r.risk_amt ? "–" : signed(v / r.risk_amt, 2); },
      cls: (r) => tone(livePnl(r, priceOf(r.symbol))),
    },
  ];
  if (full) {
    cols.push(
      { header: "To stop", right: true, cell: (r) => { const px = priceOf(r.symbol); return px ? pct(Math.abs(px - r.stop) / px, 2) : "–"; } },
      { header: "To target", right: true, cell: (r) => { const px = priceOf(r.symbol); return px ? pct(Math.abs(r.tp - px) / px, 2) : "–"; } },
      { header: "Liq price", right: true, cell: (r) => price(r.liq) },
      { header: "Margin", right: true, cell: (r) => num(r.margin) },
      { header: "Risk $", right: true, cell: (r) => num(r.risk_amt) },
      { header: "Funding", right: true, cell: (r) => num(r.funding, 3) },
      { header: "Open for", right: true, cell: (r) => ago(r.entry_ts) },
      { header: "Mode", cell: (r) => <span className={`badge ${r.mode === "live" ? "border-red-500/60 bg-red-500/10 text-red-500" : "border-sky-500/50 text-sky-500"}`}>{r.mode.toUpperCase()}</span> },
      ...(onClose ? [{ header: "Action", cell: (r: Position) => <button className="btn border-red-500/50 text-red-500" onClick={() => onClose(r)}>Close Position</button> }] : []),
    );
  }
  return <DataTable rows={rows} cols={cols} rowKey={(r) => r.id} empty="No open positions." />;
}
