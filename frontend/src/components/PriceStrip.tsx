import { useLive } from "../hooks/live";
import { price } from "../lib/format";

export function PriceStrip({ symbols, onPick, active }: { symbols: string[]; onPick?: (s: string) => void; active?: string }) {
  const { prices, priceOf } = useLive();
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-4">
      {symbols.map((s) => {
        const lp = prices[s];
        const px = priceOf(s);
        return (
          <button key={s} onClick={() => onPick?.(s)}
            className={`panel p-3 text-left transition ${active === s ? "!border-sky-500" : ""} ${onPick ? "hover:!border-sky-500" : "cursor-default"}`}>
            <div className="flex items-center justify-between">
              <span className="text-sm font-semibold">{s}</span>
              <span className={`text-xs ${lp ? "text-emerald-500" : "text-slate-500"}`}>{lp ? "live" : "bot price"}</span>
            </div>
            <div key={px ?? 0} className={`mt-1 inline-block rounded px-1 text-xl font-semibold tabular-nums ${lp?.dir === 1 ? "flash-up text-up" : lp?.dir === -1 ? "flash-down text-down" : ""}`}>
              {price(px)}
            </div>
          </button>
        );
      })}
    </div>
  );
}
