"""CLI: python -m cryptoquant.main <command>

  gen-keys                                  print fresh CQ_JWT_SECRET / CQ_MASTER_KEY values
  create-admin --email E [--password P]     create (or promote) an operator account
  run                                       worker: runs every customer's bot (start several to scale out)
  api                                       dashboard + REST API server
  kill [--email E | --all-live]             emergency stop through the database
  check | history | stream | signals | backtest | walkforward | feedtest | smoketest   (research / diagnostics,
                                            use the single DELTA_* credentials in .env)
"""
import argparse
import asyncio
import getpass
import logging
import sys
import time

from . import alerts as alerts_mod
from .config import load_settings, validate_runtime
from .data import candles
from .data.engine import MarketDataEngine
from .data.feed import MarketFeed
from .db import BotSettings, User, make_session
from .exchange.delta_client import DeltaClient
from .log import setup_logging

log = logging.getLogger("cryptoquant")


def require_runtime(s):
    problems = validate_runtime(s)
    if problems:
        sys.exit("Configuration problems:\n  - " + "\n  - ".join(problems))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check", "history", "stream", "signals", "backtest", "walkforward",
                                    "smoketest", "feedtest", "run", "api", "kill", "gen-keys", "create-admin"])
    ap.add_argument("--symbol"); ap.add_argument("--tf")
    ap.add_argument("--train-bars", type=int, default=8000)
    ap.add_argument("--test-bars", type=int, default=2000)
    ap.add_argument("--funding", help="CSV with columns ts,rate")
    ap.add_argument("--out", default="results")
    ap.add_argument("--roundtrip", action="store_true")
    ap.add_argument("--seconds", type=int, default=60)
    ap.add_argument("--email"); ap.add_argument("--password"); ap.add_argument("--all-live", action="store_true")
    args = ap.parse_args()
    setup_logging()
    s = load_settings()
    client = DeltaClient(s.rest_url, s.api_key, s.api_secret)
    alerter = alerts_mod.Alerter(s.telegram_token, "")

    if args.cmd == "check":
        log.info("env=%s region=%s url=%s", s.env, s.region, s.rest_url)
        pm = client.product_map(s.symbols)
        for sym, p in pm.items():
            log.info("%s: id=%s contract_value=%s tick=%s settling=%s type=%s", sym, p["id"],
                     p["contract_value"], p["tick_size"], p["settling"], p["contract_type"])
        if s.api_key:
            log.info("balances: %s", client.wallet_balances())
            log.info("positions: %s", client.positions())
            log.info("open orders: %s", client.open_orders())
            log.info("private API OK")
        else:
            log.info("no API key set: public API OK, private checks skipped")

    elif args.cmd == "history":
        Session = make_session(s.database_url)
        for sym in s.symbols:
            for tf in s.timeframes:
                df = candles.fetch_history(client, sym, tf, s.history_days)
                n = candles.save(Session, sym, tf, df)
                log.info("%s %s: %d candles saved, issues=%s", sym, tf, n,
                         candles.validate(df, tf) or "none")

    elif args.cmd == "signals":
        from .strategy.engine import StrategyParams, latest_signal
        Session = make_session(s.database_url)
        p = StrategyParams.from_dict(s.strategy)
        for sym in s.symbols:
            tf = s.trade_timeframe
            df = candles.load(Session, sym, tf)
            if len(df) < 250:
                log.info("%s %s: not enough candles (%d)", sym, tf, len(df)); continue
            if df.iloc[-1].ts + candles.TF_SECONDS[tf] > time.time():
                df = df.iloc[:-1]
            htf = candles.load(Session, sym, p.htf_timeframe) if p.use_htf else None
            log.info("%s %s: %s", sym, tf, latest_signal(df, p, tf, htf) or "no signal")

    elif args.cmd in ("backtest", "walkforward"):
        from .backtest import cli as btcli
        btcli.run(args, s, make_session(s.database_url))

    elif args.cmd == "smoketest":
        if s.env == "live":
            sys.exit("smoketest only runs on testnet (set DELTA_ENV=testnet)")
        from .trader import smoketest
        smoketest.run(client, args.symbol or s.symbols[0], args.roundtrip)

    elif args.cmd == "feedtest":
        import json as _json
        eng = MarketDataEngine(client, s.symbols, s.trade_timeframe, ws_url=s.ws_url if s.use_websocket else None,
                               stale_seconds=s.stale_data_seconds, rest_poll_seconds=s.rest_fallback_poll_seconds,
                               on_alert=lambda t: print("ALERT:", t))
        print(f"WebSocket: {s.ws_url if s.use_websocket else 'disabled'}")
        eng.start()
        t0 = time.time()
        while time.time() - t0 < args.seconds:
            eng.maintain()
            h = eng.health()
            print(_json.dumps(dict(mode=h["mode"], ws=h["ws_connected"], last_msg_age=h["last_msg_age"],
                                   healthy=h["healthy"], prices=eng.prices(), reconnects=h["reconnects"])))
            time.sleep(5)
        print("\nmessages received by type:", dict(eng.msg_counts))
        for k, v in eng.samples.items():
            print(f"  sample {k}: {v}")
        for sym in s.symbols:
            c = eng.candles(sym)
            print(sym, "closed candles:", len(c), "last:", c.tail(1).to_dict("records"))
        eng.stop()

    elif args.cmd == "run":
        require_runtime(s)
        from .security import Vault
        from .trader.supervisor import Supervisor
        sup = Supervisor(s, make_session(s.database_url, s.db_pool_size), Vault(s.master_key))
        sup.run_forever()

    elif args.cmd == "api":
        require_runtime(s)
        import uvicorn
        from .api import create_app
        uvicorn.run(create_app(make_session(s.database_url, s.db_pool_size), s), host=s.api_host,
                    port=s.api_port, proxy_headers=s.trust_proxy, forwarded_allow_ips="*" if s.trust_proxy else None)

    elif args.cmd == "gen-keys":
        import secrets
        from .security import generate_master_key
        print(f"CQ_JWT_SECRET={secrets.token_urlsafe(48)}")
        print(f"CQ_MASTER_KEY={generate_master_key()}")
        print("\nKeep CQ_MASTER_KEY safe and backed up: without it stored exchange keys cannot be decrypted.")

    elif args.cmd == "create-admin":
        from sqlalchemy import select
        from . import accounts as acc
        if not args.email:
            sys.exit("--email is required")
        S = make_session(s.database_url, s.db_pool_size)
        with S() as db:
            existing = db.scalar(select(User).where(User.email == acc.normalize_email(args.email)))
            if existing:
                existing.role = "admin"; db.commit(); print(f"{existing.email} is now an admin."); return
        pw = args.password or getpass.getpass("Password: ")
        try:
            u = acc.create_user(S, s, args.email, pw, role="admin")
        except acc.AccountError as e:
            sys.exit(str(e))
        print(f"Admin {u.email} created.")

    elif args.cmd == "kill":
        import json as _json
        from sqlalchemy import select
        from .db import Command
        from .trader.store import kv_set
        S = make_session(s.database_url, s.db_pool_size)
        with S() as db:
            if args.all_live:
                kv_set(S, "halt_live", "1")
                uids = [b.user_id for b in db.scalars(select(BotSettings).where(BotSettings.mode == "live"))]
            elif args.email:
                u = db.scalar(select(User).where(User.email == args.email.strip().lower()))
                if u is None:
                    sys.exit("no such user")
                uids = [u.id]
            else:
                sys.exit("use --email USER or --all-live")
            for uid in uids:
                db.add(Command(user_id=uid, kind="kill", payload={}, status="pending", created_at=int(time.time())))
            db.commit()
        print(f"Kill queued for {len(uids)} bot(s)." + (" Live entries are halted platform-wide (admin can lift it)." if args.all_live else ""))

    elif args.cmd == "stream":
        async def handle(msg):
            if str(msg.get("type", "")).startswith("candlestick"):
                log.debug("candle %s", msg)
        feed = MarketFeed(s.ws_url, s.symbols, s.timeframes, handle, alerter, s.stale_data_seconds)
        alerter.send(f"CryptoQuant feed starting ({s.env})")
        asyncio.run(feed.run())


if __name__ == "__main__":
    main()
