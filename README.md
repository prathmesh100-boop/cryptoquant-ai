# CryptoQuant: multi-user algorithmic trading platform

Customers register, connect **their own** Delta Exchange API key, and run the platform's strategy on their own
account. Everyone starts in **paper trading**; a gear icon opens **Trading Mode**, where a guided, server-validated
wizard promotes the setup to **live** (exchange testnet or real money) and can switch back.

* Strategy, backtester and market-data engine: unchanged from the original project (see `STRATEGY.md`, `BACKTEST.md`).
* New: accounts, encrypted per-user exchange keys, per-user bots, paper→live promotion, admin tools, Docker deployment.

| Doc | What it covers |
|---|---|
| `SETUP.md` | Install, first run, creating an admin, going to production |
| `docs/ARCHITECTURE.md` | Components, data model, request/command flow, scaling |
| `docs/SECURITY.md` | What is protected and how, and what is NOT covered yet |
| `docs/GO_LIVE.md` | The paper→live rules, and what "transfer" means |

## Quick start (local)
```bash
python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
cp .env.example .env && python -m cryptoquant.main gen-keys   # paste both values into .env
python -m cryptoquant.main create-admin --email you@example.com
python -m cryptoquant.main api     # terminal 1: dashboard + API  -> http://127.0.0.1:8000
python -m cryptoquant.main run     # terminal 2: worker that runs every user's bot
```
Tests: `pytest` (backend, 86) and `cd frontend && npm test` (18).

## Important
* Trading leveraged crypto derivatives can lose all of the capital. Nothing here guarantees profit.
* Running a service that trades customers' accounts may be a regulated activity where you operate. Get legal advice
  before onboarding real-money customers. `ALLOW_REAL_MONEY=false` (default) keeps real-money trading switched off.
