# Backtest notes

Run: `python -m cryptoquant.main backtest|walkforward --symbol BTCUSD --tf 15m`

## Fill model
Entry at next bar open + slippage; stop = market (taker + slippage, gaps fill at open);
take-profit = limit (maker, no slippage); stop wins if both are in one bar.

## Risk model
Position size = (equity x risk_per_trade) / stop distance, capped at equity x leverage.
Trades are skipped if the stop is beyond the liquidation price. Daily loss limit blocks new
entries; max drawdown flattens and halts.

## Not modelled
Partial fills, order-book depth, exchange outages, ADL/insurance fund, tiered fees,
inverse-contract PnL. Fee, maintenance margin and funding defaults are PLACEHOLDERS.

## Reading walk-forward output
Only the stitched out-of-sample result counts. Treat it as promising only if: enough trades
(100+), OOS return is the same order as in-sample, chosen params are stable across windows,
and it still works with fees doubled.
