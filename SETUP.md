# Setup

## 1. Local
1. `pip install -r requirements.txt` (Python 3.11+). Frontend only if you change the UI: `cd frontend && npm i && npm run deploy`.
2. `cp .env.example .env`, then `python -m cryptoquant.main gen-keys` and paste `CQ_JWT_SECRET` / `CQ_MASTER_KEY`.
   **Back up `CQ_MASTER_KEY`**: without it stored exchange keys cannot be decrypted.
3. Start `api` and `run` (two processes). Open the dashboard and create an account: it begins in PAPER mode immediately.
4. Make yourself operator: `python -m cryptoquant.main create-admin --email you@example.com` (an **Admin** tab appears).

## 2. Production (Docker)
```bash
cp .env.example .env     # set CQ_JWT_SECRET, CQ_MASTER_KEY, POSTGRES_PASSWORD, CQ_DOMAIN, PLATFORM_EGRESS_IP
docker compose up -d --build
docker compose run --rm api python -m cryptoquant.main create-admin --email you@example.com
docker compose up -d --scale worker=3        # more capacity; workers share users via DB leases
```
Caddy terminates HTTPS automatically for `CQ_DOMAIN`. Give the **worker** hosts a static outbound IP and put it in
`PLATFORM_EGRESS_IP`; customers whitelist it on their exchange API key.

## 3. Rollout checklist
1. Run with `ALLOW_REAL_MONEY=false` (default): users paper-trade and can use exchange **testnet** keys.
2. Dogfood live on testnet for several days with several accounts. Watch Admin → Workers and users' Activity logs.
3. Only then set `ALLOW_REAL_MONEY=true`, with a conservative `promotion:` gate in `config.yaml` and small `limits`.
4. Emergency tools: Admin → *Halt all live entries*; `main kill --all-live`; `main kill --email USER`; suspend a user.

## 4. Operations
* Back up Postgres and the master key (separately). Key rotation: put the new key **first**: `CQ_MASTER_KEY=NEW,OLD`.
* Tables are created automatically on first start. Adopt Alembic migrations before your first production release.
* A fresh database is required when upgrading from the old single-user version (its tables had no `user_id`).
