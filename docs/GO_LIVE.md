# Paper → Live ("transfer")

Open the **gear** in the top bar → **Trading Mode**. The wizard:
1. **Paper results**: trades, days, win rate, profit factor, P&L, max drawdown.
2. **Account & capital**: choose a connected exchange account and a **capital cap**; optionally close open paper positions.
3. **Confirm**: the server re-runs every check; you enter your password, type `ENABLE LIVE TRADING`, and (real money) tick the risk acknowledgement.

Carries over: symbols, risk limits, capital cap, the platform strategy. Does **not** carry over: open paper positions
(a simulated fill cannot become a real one at the same price) and paper P&L (kept separately as your track record).

Server-enforced checks: exchange account connected, key attested trade-only, exchange reachable and key accepted,
symbols listed, **exchange account flat** on your symbols, wallet funded, risk within limits. Real money also needs:
operator enabled it with no halt, a capital cap, and the paper gate (`promotion:` in `config.yaml`: min trades, min
days, optional min profit factor / positive P&L). Exchange **testnet** skips the gate.

After switching, the bot starts **paused**; press Resume when ready. Going back to paper needs a flat live book
(Positions → Close all, or the kill switch). Every switch is audit-logged with the paper stats at that moment.
