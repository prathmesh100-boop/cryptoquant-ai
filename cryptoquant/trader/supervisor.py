"""Supervisor: runs every customer's bot in one process (and several supervisors can run side by side).

            +--------------------------- Supervisor (one per worker) ---------------------------+
            |  FeedPool: one shared public market-data engine per (region, env)                  |
            |  reconcile(): start/stop/restart one BotThread per active user                     |
            |  leases: DB row per user -> at most ONE worker runs a given user's bot             |
            +------------------------------------------------------------------------------------+

Scaling out = start more workers. They compete for per-user leases, so no user is ever traded twice.
"""
import logging
import os
import socket
import threading
import time
import uuid
from typing import Optional

from sqlalchemy import select, update

from .. import alerts as alerts_mod
from ..backtest.engine import BTConfig
from ..config import Settings, merged_bt, rest_url_for, ws_url_for
from ..data import candles as candles_mod
from ..data.engine import MarketDataEngine
from ..db import BotSettings, Command, ExchangeAccount, User
from ..exchange.delta_client import DeltaClient
from ..security import Vault
from ..strategy.engine import StrategyParams, latest_signal
from .live import LiveBroker
from .paper import PaperBroker
from .risk import RiskConfig, RiskManager
from .runner import LeaseLost, Runner
from .store import Scope, kv_set, log_event, ukv_set

log = logging.getLogger(__name__)
LEASE_TTL = 60            # seconds; renewed every reconcile (~3s)
RECONCILE_EVERY = 3.0
MAX_BACKOFF = 300.0


# ====================================================================== market data
class Feed:
    def __init__(self, key, client, products, engine):
        self.key, self.client, self.products, self.engine = key, client, products, engine
        self.last_sig = None

    def signature(self):
        """Changes whenever any symbol gets a new CLOSED candle: used to wake the bots right away."""
        return tuple((s, int(self.engine.candles(s).ts.iloc[-1]) if len(self.engine.candles(s)) else 0)
                     for s in self.engine.symbols)


class FeedPool:
    """One public market-data engine per exchange target, shared by every bot that trades on it."""

    def __init__(self, s: Settings, client_factory=DeltaClient, engine_factory=MarketDataEngine, alert=None):
        self.s, self.client_factory, self.engine_factory = s, client_factory, engine_factory
        self.alert = alert or (lambda text: log.warning("FEED: %s", text))
        self._feeds, self._locks, self._guard = {}, {}, threading.Lock()

    def get(self, region, env) -> Feed:
        key = (region, env)
        with self._guard:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:                                       # one bootstrap per feed, even with many bots waiting
            feed = self._feeds.get(key)
            if feed is None:
                client = self.client_factory(rest_url_for(region, env))
                products = client.product_map(self.s.symbols, strict=False)
                if not products:
                    raise RuntimeError(f"no tradable symbols found on {region}/{env}")
                engine = self.engine_factory(
                    client, list(products), self.s.trade_timeframe,
                    htf=StrategyParams.from_dict(self.s.strategy).htf_timeframe
                    if StrategyParams.from_dict(self.s.strategy).use_htf else None,
                    ws_url=ws_url_for(region, env) if self.s.use_websocket else None,
                    stale_seconds=self.s.stale_data_seconds, rest_poll_seconds=self.s.rest_fallback_poll_seconds,
                    on_alert=self.alert)
                engine.start()
                feed = Feed(key, client, products, engine)
                self._feeds[key] = feed
                log.info("market feed started: %s/%s symbols=%s", region, env, list(products))
            return feed

    def started(self):
        with self._guard:
            return list(self._feeds.values())

    def maintain_all(self):
        for f in self.started():
            try:
                f.engine.maintain()
            except Exception:
                log.exception("feed maintain failed for %s", f.key)

    def stop_all(self):
        for f in self.started():
            try:
                f.engine.stop()
            except Exception:
                log.exception("feed stop failed for %s", f.key)


class SignalCache:
    """Strategy params are platform-owned, so one signal computation serves every user on the same feed."""

    def __init__(self):
        self._lock = threading.Lock()
        self._val = {}

    def get(self, feed_key, sym, df, params, tf, htf):
        ts = int(df.ts.iloc[-1]) if len(df) else 0
        key = (feed_key, sym, ts)
        with self._lock:
            if key in self._val:
                return self._val[key]
            sig = latest_signal(df, params, tf, htf)
            self._val = {k: v for k, v in self._val.items() if k[2] >= ts - 2 * 14400}   # keep it small
            self._val[key] = sig
            return sig


# ====================================================================== one bot
class BotThread(threading.Thread):
    def __init__(self, sup: "Supervisor", uid: int, fingerprint):
        super().__init__(name=f"bot-{uid}", daemon=True)
        self.sup, self.uid, self.fingerprint = sup, uid, fingerprint
        self.wake_evt = threading.Event()
        self.stop_evt = threading.Event()
        self.runner: Optional[Runner] = None
        self.feed_key = None
        self.ready_at: Optional[float] = None       # set once startup() succeeded
        self.failed: Optional[str] = None

    def wake(self):
        self.wake_evt.set()

    def request_stop(self):
        self.stop_evt.set()
        self.wake_evt.set()

    def run(self):
        S, uid = self.sup.S, self.uid
        lease_lost = False
        try:
            self.runner = self.sup.build_runner(uid, lease_ok=lambda: self.sup.lease_ok(uid))
            self.feed_key = getattr(self.runner, "feed_key", None)
            self.runner.startup()
            self.ready_at = self.sup.clock()
            while not self.stop_evt.is_set():
                self.runner.run_tick_safely()
                self.wake_evt.wait(self.runner.next_wait())
                self.wake_evt.clear()
        except LeaseLost:
            lease_lost = True
            log.warning("bot %s stopped: lease lost", uid)
        except Exception as e:
            self.failed = str(e)[:300]
            log.exception("bot %s failed", uid)
            try:
                ukv_set(S, uid, "engine_status", "error")
                ukv_set(S, uid, "engine_stop_error", self.failed)
                ukv_set(S, uid, "heartbeat", 0)
                log_event(S, uid, "error", "bot_failed", self.failed)
            except Exception:
                log.exception("could not record failure for bot %s", uid)
        finally:
            if self.runner is not None and not lease_lost and not self.failed:
                try:
                    self.runner.shutdown()
                except Exception:
                    log.exception("bot %s shutdown bookkeeping failed", uid)


# ====================================================================== supervisor
class Supervisor:
    def __init__(self, s: Settings, S, vault: Vault, feeds: Optional[FeedPool] = None,
                 worker_id: Optional[str] = None, client_factory=DeltaClient, clock=time.time):
        self.s, self.S, self.vault, self.clock = s, S, vault, clock
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self.client_factory = client_factory
        self.feeds = feeds or FeedPool(s, client_factory=client_factory)
        self.params = StrategyParams.from_dict(s.strategy)
        self.signals = SignalCache()
        self.bots: dict = {}
        self._lease_until: dict = {}
        self._backoff: dict = {}            # uid -> (next_try_ts, delay)
        self._last_reconcile = 0.0
        self._stop = threading.Event()

    # ---------------- leases ----------------
    def lease_ok(self, uid) -> bool:
        return self.clock() < self._lease_until.get(uid, 0)

    def _acquire_lease(self, uid) -> bool:
        now = int(self.clock())
        with self.S() as db:
            n = db.execute(update(BotSettings).where(
                BotSettings.user_id == uid,
                (BotSettings.lease_owner.is_(None)) | (BotSettings.lease_owner == self.worker_id)
                | (BotSettings.lease_expires < now))
                .values(lease_owner=self.worker_id, lease_expires=now + LEASE_TTL)).rowcount
            db.commit()
        if n == 1:
            self._lease_until[uid] = now + LEASE_TTL - 10        # local deadline with a safety margin
        return n == 1

    def _release_lease(self, uid):
        self._lease_until.pop(uid, None)
        with self.S() as db:
            db.execute(update(BotSettings).where(BotSettings.user_id == uid, BotSettings.lease_owner == self.worker_id)
                       .values(lease_owner=None, lease_expires=0))
            db.commit()

    # ---------------- building a user's bot ----------------
    def _load(self, uid):
        with self.S() as db:
            bot = db.get(BotSettings, uid)
            user = db.get(User, uid)
            acct = db.get(ExchangeAccount, bot.live_account_id) if bot and bot.live_account_id else None
            for o in (bot, user, acct):
                if o is not None:
                    db.expunge(o)
        return user, bot, acct

    def build_runner(self, uid, lease_ok) -> Runner:
        s = self.s
        user, bot, acct = self._load(uid)
        if user is None or bot is None or user.status != "active":
            raise RuntimeError("user is not active")
        risk_cfg = RiskConfig.from_dict({**(s.risk or {}), **(bot.risk or {})})
        bt = BTConfig.from_dict(merged_bt(s, {**(s.risk or {}), **(bot.risk or {})}))
        alerter = alerts_mod.Alerter(s.telegram_token, bot.telegram_chat_id or "")
        tf_sec = candles_mod.TF_SECONDS[s.trade_timeframe]

        if bot.mode == "live":
            if acct is None or acct.user_id != uid:
                raise RuntimeError("LIVE mode needs a connected exchange account")
            if acct.env == "live" and not s.allow_real_money:
                raise RuntimeError("Real-money trading is disabled by the platform operator (ALLOW_REAL_MONEY)")
            feed = self.feeds.get(acct.region, acct.env)
            symbols = [x for x in bot.symbols if x in feed.products]
            if not symbols:
                raise RuntimeError(f"none of your symbols are listed on {acct.region}/{acct.env}")
            key = self.vault.decrypt(acct.api_key_enc, uid, "api_key")
            secret = self.vault.decrypt(acct.api_secret_enc, uid, "api_secret")
            client = self.client_factory(rest_url_for(acct.region, acct.env), key, secret)
            sc = Scope(uid, "live", acct.id)
            broker = LiveBroker(client, self.S, sc, {x: feed.products[x] for x in symbols}, risk_cfg, alerter,
                                taker_fee=bt.taker_fee, capital_cap=float(bot.live_capital_cap or 0))
        else:
            feed = self.feeds.get(s.data_region, s.data_env)
            symbols = [x for x in bot.symbols if x in feed.products]
            if not symbols:
                raise RuntimeError("none of your symbols are available on the market-data feed")
            client = feed.client
            sc = Scope(uid, "paper", 0)
            broker = PaperBroker(self.S, sc, bt, risk_cfg, float(bot.paper_equity), alerter, tf_sec)

        cache = self.signals
        feed_key = feed.key
        runner = Runner(s, self.S, sc, client, broker, RiskManager(risk_cfg), self.params, feed.products, alerter,
                        feed.engine, symbols,
                        signal_fn=lambda sym, df, p, tf, htf: cache.get(feed_key, sym, df, p, tf, htf),
                        lease_ok=lease_ok, settings_version=bot.version)
        runner.feed_key = feed_key
        return runner

    # ---------------- reconcile ----------------
    @staticmethod
    def _fingerprint(bot, acct):
        return (bot.mode, bot.live_account_id if bot.mode == "live" else None,
              acct.updated_at if (acct is not None and bot.mode == "live") else None)

    def reconcile(self):
        now = self.clock()
        with self.S() as db:
            rows = list(db.execute(select(BotSettings, User).join(User, User.id == BotSettings.user_id)
                                   .where(User.status == "active")))
            accts = {a.id: a for a in db.scalars(select(ExchangeAccount))}
            desired = {}
            for bot, user in rows:
                a = accts.get(bot.live_account_id) if bot.live_account_id else None
                desired[bot.user_id] = self._fingerprint(bot, a)

        # stop what should not run (suspended/deleted users, mode or credential changes) and reap dead threads
        for uid, th in list(self.bots.items()):
            gone = uid not in desired
            changed = (not gone) and th.fingerprint != desired[uid]
            if th.is_alive():
                if not (gone or changed):
                    continue
                th.request_stop()
                th.join(timeout=15)
                if th.is_alive():
                    log.error("bot %s did not stop within 15s", uid)
                    continue
            self.bots.pop(uid, None)
            self._release_lease(uid)
            if th.failed and not (gone or changed):          # crash loop protection: exponential backoff
                delay = min(MAX_BACKOFF, max(5.0, self._backoff.get(uid, (0, 2.5))[1] * 2))
                self._backoff[uid] = (now + delay, delay)
                log.warning("bot %s failed (%s); retry in %.0fs", uid, th.failed, delay)

        # start what should run
        for uid, fp in desired.items():
            if uid in self.bots or len(self.bots) >= self.s.max_bots_per_worker:
                continue
            if self._backoff.get(uid, (0, 0))[0] > now:
                continue
            if not self._acquire_lease(uid):
                continue
            th = BotThread(self, uid, fp)
            self.bots[uid] = th
            th.start()

        # renew the leases of everything we run; give up on bots whose lease was taken over
        for uid, th in list(self.bots.items()):
            if not self._acquire_lease(uid):
                log.error("lease for user %s was taken over; stopping local bot", uid)
                th.request_stop()
            elif th.ready_at and now - th.ready_at > 60:
                self._backoff.pop(uid, None)                 # a bot that stayed up is healthy again
        self._last_reconcile = now

    # ---------------- wakeups ----------------
    def wake_on_events(self):
        for feed in self.feeds.started():
            try:
                sig = feed.signature()
            except Exception:
                continue
            if sig != feed.last_sig:
                feed.last_sig = sig
                for th in self.bots.values():
                    if th.feed_key == feed.key:
                        th.wake()
        with self.S() as db:
            pending = set(db.scalars(select(Command.user_id).where(Command.status == "pending").distinct()))
        for uid in pending:
            th = self.bots.get(uid)
            if th:
                th.wake()

    # ---------------- main loop ----------------
    def heartbeat(self):
        import json
        kv_set(self.S, f"worker:{self.worker_id}", json.dumps(dict(
            ts=int(self.clock()), bots=len(self.bots), feeds=[f"{k[0]}/{k[1]}" for k in
                                                            (f.key for f in self.feeds.started())])))

    def step(self):
        self.feeds.maintain_all()
        if self.clock() - self._last_reconcile >= RECONCILE_EVERY:
            self.reconcile()
        self.wake_on_events()
        self.heartbeat()

    def run_forever(self):
        import signal as sigmod
        if threading.current_thread() is threading.main_thread():
            for sg in (sigmod.SIGINT, sigmod.SIGTERM):
                sigmod.signal(sg, lambda *_: self._stop.set())
        log.info("supervisor %s started (max bots %d)", self.worker_id, self.s.max_bots_per_worker)
        try:
            while not self._stop.is_set():
                try:
                    self.step()
                except Exception:
                    log.exception("supervisor step failed")
                self._stop.wait(1.0)
        finally:
            self.shutdown()

    def shutdown(self):
        log.info("supervisor shutting down: stopping %d bots", len(self.bots))
        for th in self.bots.values():
            th.request_stop()
        for uid, th in list(self.bots.items()):
            th.join(timeout=20)
            self._release_lease(uid)
        self.bots.clear()
        self.feeds.stop_all()

    def stop(self):
        self._stop.set()
