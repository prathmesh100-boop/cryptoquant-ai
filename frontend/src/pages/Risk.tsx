import { Controls } from "../components/Controls";
import { Alert, Gauge, Panel, StateBadge } from "../components/ui";
import { useDashboard } from "../hooks/dashboard";
import { num, pct } from "../lib/format";

const n = (v: unknown, d: number): number => (typeof v === "number" ? v : d);

export function Risk() {
  const { config, status, positions } = useDashboard();
  const r = config?.risk ?? {};
  const equity = status?.equity ?? 0;
  const dayStart = equity - (status?.day_pnl ?? 0);
  const lossUsed = dayStart > 0 ? Math.max(0, -(status?.day_pnl ?? 0)) / dayStart : 0;
  const ddUsed = Math.max(0, -(status?.drawdown ?? 0));
  const longs = positions.filter((p) => p.side === "LONG").length;
  const shorts = positions.length - longs;
  const maxOpen = n(r.max_open_positions, 2);
  const maxRisk = maxOpen * n(r.risk_per_trade, 0.01);

  const row = (k: string, v: unknown) => (
    <tr key={k} className="border-b border-slate-100 last:border-0 dark:border-ink-700/70">
      <td className="text-slate-500 dark:text-slate-400">{k}</td><td className="text-right font-medium">{String(v)}</td>
    </tr>
  );

  return (
    <div className="space-y-4">
      {status?.state === "halted" && <Alert>Halted: {status.halt_reason || "unknown"}. Resolve it, then press Resume.</Alert>}
      <div className="grid gap-4 lg:grid-cols-2">
        <Panel title="Risk limits (live usage)">
          <div className="space-y-5">
            <Gauge label="Daily loss" used={lossUsed} limit={n(r.daily_loss_limit, 0.03)} hint="New entries are blocked once this limit is reached for the UTC day." />
            <Gauge label="Drawdown from peak" used={ddUsed} limit={n(r.max_drawdown_halt, 0.15)} hint="At the limit the bot closes everything and halts." />
            <Gauge label="Open positions" used={positions.length} limit={maxOpen} fmt={(v) => String(v)} />
            <Gauge label="Same-direction positions" used={Math.max(longs, shorts)} limit={n(r.max_same_direction, 2)} fmt={(v) => String(v)}
              hint="BTC, ETH and SOL are correlated, so same-side trades are one big bet." />
            <Gauge label="Capital at risk" used={status?.risk_exposure ?? 0} limit={maxRisk} hint="Sum of stop distances vs. maximum allowed by your settings." />
          </div>
        </Panel>
        <Panel title="Bot control">
          <div className="flex items-center gap-3"><StateBadge state={status?.state ?? "offline"} /><span className="text-sm text-slate-500">{status?.label}</span></div>
          <div className="mt-4"><Controls /></div>
          <ul className="mt-4 list-disc space-y-1 pl-5 text-xs text-slate-500">
            <li>Pause stops new entries; open positions keep their stops and targets.</li>
            <li>Kill switch closes all positions, cancels all orders and halts.</li>
            <li>Commands are picked up by your bot within a few seconds. Edit limits under Settings.</li>
          </ul>
        </Panel>
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        <Panel title="Risk settings"><table className="w-full"><tbody>{Object.entries(r).map(([k, v]) => row(k, v))}</tbody></table></Panel>
        <Panel title="Strategy settings"><table className="w-full"><tbody>{Object.entries(config?.strategy ?? {}).map(([k, v]) => row(k, v))}</tbody></table></Panel>
        <Panel title="Environment">
          <table className="w-full"><tbody>
            {row("Mode", config?.mode)}{row("Exchange env", config?.env)}{row("Symbols", config?.symbols.join(", "))}
            {row("Trade timeframe", config?.timeframe)}{row("Live capital cap", config?.live_capital_cap ? num(config.live_capital_cap) : "none")}
            {row("Bot data feed", status?.feed ? `${status.feed.mode}${status.feed.healthy ? "" : " (stale)"}` : "–")}
            {row("Feed reconnects", status?.feed?.reconnects ?? "–")}
            {row("Equity", num(equity))}{row("Peak equity", num(status?.peak))}{row("Drawdown", pct(status?.drawdown, 2))}
          </tbody></table>
        </Panel>
      </div>
    </div>
  );
}
