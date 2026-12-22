import { useEffect, useMemo, useState } from "react";
import { PositionsTable, livePnl } from "../components/PositionsTable";
import { Alert, Kpi, Panel } from "../components/ui";
import { useDashboard } from "../hooks/dashboard";
import { useLive } from "../hooks/live";
import { api, OpenOrder, Position, PositionCloseResult } from "../lib/api";
import { num, pct, price, signed, sign, tone } from "../lib/format";

export function Positions() {
  const { positions, status, refresh } = useDashboard();
  const { priceOf } = useLive();
  const [orders, setOrders] = useState<OpenOrder[]>([]);
  const [selected, setSelected] = useState<Position | null>(null);
  const [closeAll, setCloseAll] = useState(false);
  const [allPhrase, setAllPhrase] = useState("");
  const [closing, setClosing] = useState(false);
  const [notice, setNotice] = useState<{ kind: "success" | "warn" | "err"; text: string } | null>(null);
  const [results, setResults] = useState<PositionCloseResult[]>([]);
  const [cancelTarget, setCancelTarget] = useState<number | null>(null);
  const [cancelling, setCancelling] = useState<number | null>(null);
  const engineUp = ["running", "connection_lost", "reconnecting", "starting"].includes(status?.engine_status ?? "");
  const canClose = (_position: Position) => engineUp;

  const refreshOrders = async () => {
    try {
      const response = await api.orders();
      // A stale proxy or older backend may return an empty object instead of
      // the documented array. Keep the Positions page usable in that case.
      setOrders(Array.isArray(response) ? response : []);
    }
    catch (e) { setNotice({ kind: "err", text: (e as Error).message || String(e) }); }
  };
  useEffect(() => {
    void refreshOrders();
    const timer = window.setInterval(() => void refreshOrders(), 4000);
    return () => window.clearInterval(timer);
  }, []);

  const unreal = positions.reduce((a, p) => a + (livePnl(p, priceOf(p.symbol)) ?? 0), 0);
  const risk = positions.reduce((a, p) => a + p.risk_amt, 0);
  const margin = positions.reduce((a, p) => a + p.margin, 0);
  const longs = positions.filter((p) => p.side === "LONG").length;

  const syncAfterAction = async () => { await Promise.all([refresh(), refreshOrders()]); };
  const closeOne = async () => {
    if (!selected) return;
    setClosing(true); setNotice(null); setResults([]);
    try {
      const result = await api.closePosition(selected.id);
      setResults([result]);
      setNotice({ kind: result.status === "closed" ? "success" : "warn",
        text: result.status === "closed"
          ? `${result.mode?.toUpperCase() ?? selected.mode.toUpperCase()} ${selected.symbol} position closed and confirmed.`
          : result.message ?? `Close status: ${result.status}. Remaining size: ${result.remaining_contracts ?? "unconfirmed"}.` });
      if (result.status === "closed") setSelected(null);
      await syncAfterAction();
    } catch (e) { setNotice({ kind: "err", text: (e as Error).message || String(e) }); }
    finally { setClosing(false); }
  };

  const closeEverything = async () => {
    setClosing(true); setNotice(null); setResults([]);
    try {
      const response = await api.closeAllPositions(allPhrase);
      setResults(response.results);
      setNotice({ kind: response.status === "closed" ? "success" : "warn",
        text: response.status === "closed"
          ? `All ${response.closed} ${response.mode.toUpperCase()} positions were confirmed closed.`
          : `Partial result: ${response.closed} of ${response.requested} positions were confirmed closed. Review each result below.` });
      setCloseAll(false); setAllPhrase(""); await syncAfterAction();
    } catch (e) { setNotice({ kind: "err", text: (e as Error).message || String(e) }); }
    finally { setClosing(false); }
  };

  const cancelOrder = async (order: OpenOrder) => {
    setCancelling(order.id); setNotice(null);
    try {
      const result = await api.cancelOrder(order.id);
      setNotice({ kind: result.confirmed ? "success" : "err", text: `${order.mode.toUpperCase()} order ${order.id}: ${result.status}${result.confirmed ? " confirmed" : " not confirmed"}.` });
      setCancelTarget(null); await syncAfterAction();
    } catch (e) { setNotice({ kind: "err", text: (e as Error).message || String(e) }); }
    finally { setCancelling(null); }
  };

  const selectedPrice = selected ? (priceOf(selected.symbol) ?? selected.mark) : null;
  const estimatedPnl = useMemo(() => selected && selectedPrice != null
    ? sign(selected.side) * (selectedPrice - selected.entry) * selected.units - selected.entry_fee - selected.funding
    : null, [selected, selectedPrice]);

  return <div className="space-y-4">
    <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
      <Kpi label="Open positions" value={positions.length} sub={`${longs} long · ${positions.length - longs} short`} />
      <Kpi label="Live unrealized" value={signed(unreal)} tone={tone(unreal)} />
      <Kpi label="Capital at risk" value={num(risk)} sub={status?.equity ? pct(risk / status.equity, 2) + " of equity" : undefined} />
      <Kpi label="Margin used" value={num(margin)} />
    </div>

    {notice && <Alert kind={notice.kind}>{notice.text}</Alert>}
    {results.length > 0 && <Panel title="Close results"><ul className="space-y-2 text-sm">{results.map((r, i) => <li key={`${r.position_id}-${i}`} className="flex flex-wrap justify-between gap-2 border-b border-slate-200 pb-2 dark:border-ink-700"><span>{r.mode?.toUpperCase() ?? "Position"} {r.symbol ?? `#${r.position_id}`}</span><span className={r.status === "closed" ? "text-emerald-500" : "text-amber-500"}>{r.status}{r.remaining_contracts != null ? ` · ${r.remaining_contracts} contracts remain` : ""}{r.message ? ` · ${r.message}` : ""}</span></li>)}</ul></Panel>}

    {!engineUp && positions.length > 0 && <Alert kind="warn">Your trading engine is not running right now, so manual exits are unavailable. It restarts automatically; LIVE stop-loss and take-profit orders remain active on the exchange.</Alert>}
    <Panel title="Open positions" right={positions.length > 1 ? <button className="btn border-red-500/50 text-red-500" disabled={closing || !engineUp} onClick={() => { setCloseAll(true); setAllPhrase(""); }}>Close All Positions ({positions.length})</button> : undefined}>
      <PositionsTable rows={positions} full onClose={setSelected} />
      {positions.length > 0 && <p className="mt-3 text-xs text-slate-500">Exits are executed by your bot: it confirms with the exchange before a LIVE position is marked closed. Partial fills stay open and visible.</p>}
    </Panel>

    <Panel title="Pending orders">
      {orders.length === 0 ? <p className="py-4 text-center text-sm text-slate-500">No unresolved orders.</p> : <div className="overflow-x-auto"><table className="w-full border-collapse text-sm"><thead><tr className="border-b border-slate-200 text-left dark:border-ink-600"><th className="p-2">Mode</th><th className="p-2">Symbol / Kind</th><th className="p-2">Side</th><th className="p-2">Size</th><th className="p-2">Status</th><th className="p-2">Action</th></tr></thead><tbody>{orders.map((o) => <tr key={o.id} className="border-b border-slate-100 dark:border-ink-700"><td className="p-2"><span className={`badge ${o.mode === "live" ? "border-red-500/60 text-red-500" : "border-sky-500/50 text-sky-500"}`}>{o.mode.toUpperCase()}</span></td><td className="p-2">{o.symbol} · {o.kind.toUpperCase()}</td><td className="p-2">{o.side}</td><td className="p-2">{o.size}</td><td className="p-2">{o.status}</td><td className="p-2">{cancelTarget === o.id ? <span className="flex gap-1"><button className="btn border-red-500/50 text-red-500" disabled={!engineUp || cancelling === o.id} onClick={() => void cancelOrder(o)}>{cancelling === o.id ? "Cancelling…" : "Confirm Cancel"}</button><button className="btn" onClick={() => setCancelTarget(null)}>Keep</button></span> : <button className="btn" disabled={!engineUp || cancelling != null} onClick={() => setCancelTarget(o.id)}>Cancel Order</button>}</td></tr>)}</tbody></table></div>}
      
    </Panel>

    {selected && <div className="fixed inset-0 z-[110] flex items-center justify-center overflow-y-auto bg-black/75 p-3 sm:p-6" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget && !closing) setSelected(null); }}><section className="panel my-auto max-h-[calc(100dvh-24px)] w-full max-w-lg overflow-y-auto p-5 shadow-2xl sm:p-6" role="dialog" aria-modal="true" aria-labelledby="close-position-title"><header className="flex items-start justify-between gap-3"><div><p className="panel-title">Confirm manual exit</p><h2 id="close-position-title" className="mt-1 text-xl font-semibold">{selected.symbol} {selected.side}</h2></div><button className="btn !px-2" disabled={closing} onClick={() => setSelected(null)} aria-label="Close confirmation">✕</button></header><dl className="mt-4 grid grid-cols-2 gap-3 rounded-xl border border-slate-200 p-4 text-sm dark:border-ink-600"><dt className="text-slate-500">Mode</dt><dd className={selected.mode === "live" ? "font-bold text-red-500" : "font-bold text-sky-500"}>{selected.mode.toUpperCase()}</dd><dt className="text-slate-500">Quantity</dt><dd>{selected.contracts} contracts · {num(selected.units, 4)} units</dd><dt className="text-slate-500">Entry price</dt><dd>{price(selected.entry)}</dd><dt className="text-slate-500">Current price</dt><dd>{selectedPrice == null ? "Unavailable" : price(selectedPrice)}</dd><dt className="text-slate-500">Estimated P&amp;L</dt><dd className={tone(estimatedPnl)}>{estimatedPnl == null ? "Unavailable" : signed(estimatedPnl)} <span className="text-xs text-slate-500">before exit fee</span></dd></dl>{selected.mode === "live" ? <div className="mt-4 rounded-lg border border-red-500/60 bg-red-500/10 p-3 text-sm text-red-500"><strong>REAL MONEY WARNING</strong><p className="mt-1">This submits a market reduce-only order to Delta Exchange. The position is marked closed only after the exchange reports it flat. Partial fills remain open and visible.</p></div> : <p className="mt-4 rounded-lg border border-sky-500/40 bg-sky-500/5 p-3 text-sm text-sky-600 dark:text-sky-400">PAPER simulated exit. Uses the configured taker slippage and fees. No exchange order is sent.</p>}<div className="mt-5 flex justify-end gap-2"><button className="btn" disabled={closing} onClick={() => setSelected(null)}>Cancel</button><button className="btn border-red-500/50 text-red-500" disabled={closing || !canClose(selected) || selectedPrice == null} onClick={() => void closeOne()}>{closing ? "Closing…" : `Confirm ${selected.mode.toUpperCase()} Close`}</button></div></section></div>}

    {closeAll && <div className="fixed inset-0 z-[110] flex items-center justify-center overflow-y-auto bg-black/75 p-3 sm:p-6" role="presentation"><section className="panel my-auto max-h-[calc(100dvh-24px)] w-full max-w-lg overflow-y-auto p-5 shadow-2xl sm:p-6" role="dialog" aria-modal="true" aria-labelledby="close-all-title"><p className="panel-title">Bulk position exit</p><h2 id="close-all-title" className="mt-1 text-xl font-semibold">Close {positions.length} {status?.mode.toUpperCase()} positions?</h2><div className={`mt-4 rounded-lg border p-3 text-sm ${status?.mode === "live" ? "border-red-500/60 bg-red-500/10 text-red-500" : "border-sky-500/40 bg-sky-500/5 text-sky-600 dark:text-sky-400"}`}>{status?.mode === "live" ? "This submits a separate reduce-only real-money market close for each position." : "Each PAPER position is simulated with configured slippage and fees; no exchange orders are sent."} Each result is reported independently.</div><label className="mt-4 block text-sm">Type <code className="font-bold">CLOSE ALL</code><input className="input mt-2 w-full" value={allPhrase} onChange={(e) => setAllPhrase(e.target.value)} autoComplete="off" /></label><div className="mt-5 flex justify-end gap-2"><button className="btn" disabled={closing} onClick={() => setCloseAll(false)}>Cancel</button><button className="btn border-red-500/50 text-red-500" disabled={closing || allPhrase !== "CLOSE ALL" || !engineUp} onClick={() => void closeEverything()}>{closing ? "Closing positions…" : `Confirm Close ${positions.length}`}</button></div></section></div>}
  </div>;
}
