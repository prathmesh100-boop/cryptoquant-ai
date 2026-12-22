# Strategy spec: Trend-Pullback (v0.1)

Evaluated on **closed candles only**. A signal on bar t means "enter at the open of bar t+1".

## Core (always on)
| Rule | Long | Short |
|---|---|---|
| Trend | EMA20 > EMA50 > EMA200 | EMA20 < EMA50 < EMA200 |
| Strength | ADX(14) >= 20 | same |
| Trigger | prior close <= EMA20 and current close > EMA20 | prior close >= EMA20 and current close < EMA20 |
| Stop | entry - 2.0 x ATR(14) | entry + 2.0 x ATR(14) |
| Target | entry + 2R | entry - 2R |
| Sanity | skip if stop distance > 5% of price | same |

Risk/reward is fixed at 1:2 by construction.

## Optional filters (all default OFF)
| Flag | Rule |
|---|---|
| use_rsi | long needs RSI >= 50, short needs RSI <= 50 |
| use_volume | volume >= 1.5 x average of the previous 20 bars |
| use_vwap | long above daily VWAP, short below |
| use_htf | higher-timeframe EMA20/50 direction agrees (only closed HTF candles) |
| use_sweep | within last 3 bars, wick took out the last confirmed swing level and closed back inside |
| use_funding | skip longs when funding > max, shorts when funding < -max (needs `funding_rate` column) |

## Definitions
- **Swing high/low:** highest high / lowest low over 3 bars each side. Only known 3 bars later.
- **Liquidity sweep:** bullish = low < last swing low and close > it; bearish = mirror.
- **"Smart money":** deliberately not a rule. Anything here must be written as a testable rule like the sweep above.

## Workflow
Enable filters one at a time in Phase 3 and keep one only if out-of-sample results improve.
