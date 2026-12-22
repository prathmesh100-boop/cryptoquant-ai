# Architecture

```
 Browser ──HTTPS──> Caddy ──> API (FastAPI, N replicas OK) ──> Postgres <── Worker(s) (Supervisor)
                                  │  auth, validation, read models              │ one BotThread per active user
                                  └──────── command mailbox (commands table) ───┘ shared market-data feeds
```
**API** never trades. It authenticates, validates, writes settings, and queues *commands*
(pause/resume/kill/close/cancel), then waits briefly for the bot's result.

**Worker (Supervisor)** loads active users every ~3 s and keeps one `BotThread` per user.
* `FeedPool`: one public market-data engine per (region, env), shared by every bot on it.
* `SignalCache`: strategy params are platform-owned, so each signal is computed once per candle and shared.
* **Leases** (`bot_settings.lease_owner/lease_expires`): a worker may run a user only while it holds the lease
  (60 s TTL, renewed every ~3 s). Start more workers to scale; none can run the same user twice. A bot checks its lease
  before every tick and before every order, and stops if it is lost.
* **Single writer**: only a user's own bot thread mutates that user's positions/orders. Manual closes arrive as
  commands, so there are no cross-process races or file locks.
* Mode/account/credential change → bot is stopped and rebuilt with the new broker. Risk/symbol/cap changes are
  hot-reloaded. LIVE always (re)starts **paused**.

## Data model (`db.py`)
`users` · `exchange_accounts` (encrypted key+secret) · `bot_settings` (mode, account, symbols, risk, caps, lease) ·
`positions/trades/orders/signals/equity_snaps` (all `user_id` + `account_id`; 0 = paper) · `user_kv` · `commands` ·
`audit_log` · `events` · `candles`/`kv` (platform). Paper, testnet and each real account keep **separate** histories.

## Per-user risk boundaries
Users edit only `risk_per_trade, leverage, max_open_positions, max_same_direction, daily_loss_limit,
max_drawdown_halt`, symbols, paper balance (locked once trading starts) and live capital cap, all clamped to `limits:`
in `config.yaml`. Strategy, maintenance margin and trailing are platform-owned.

## Known limits / roadmap
* Thread-per-bot suits hundreds of users per worker; beyond that move to a worker-pool tick scheduler.
* The WebSocket push polls the DB every ~2.5 s per connected user; use pub/sub (Redis) at scale.
* The rate limiter is in-process; use a shared store with several API replicas.
* Delta Exchange is the only venue.
* Not included: Alembic migrations, email verification/password reset, TOTP 2FA, billing/subscriptions.
