import { feed, TF_SECONDS } from "./config";
import type { Candle } from "./deltaSocket";

/** Public candle history from Delta Exchange India production. */
export async function fetchCandles(symbol: string, tf: string, bars = 500): Promise<Candle[]> {
  const end = Math.floor(Date.now() / 1000);
  const start = end - bars * (TF_SECONDS[tf] ?? 900);
  const url = `${feed.rest}/v2/history/candles?resolution=${tf}&symbol=${encodeURIComponent(symbol)}&start=${start}&end=${end}`;
  const r = await fetch(url);
  if (!r.ok) throw new Error(`candle history HTTP ${r.status}`);
  const j = (await r.json()) as { result?: Array<Record<string, number | string>> };
  const byTime = new Map<number, Candle>();
  for (const x of j.result ?? []) {
    const time = Number(x.time);
    if (!Number.isFinite(time)) continue;
    byTime.set(time, { time, open: +x.open, high: +x.high, low: +x.low, close: +x.close, volume: +(x.volume ?? 0) });
  }
  return [...byTime.values()].sort((a, b) => a.time - b.time);
}
