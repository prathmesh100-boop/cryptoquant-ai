"""Per-user trading loop (paper or live).

One ``Runner`` serves ONE customer. The supervisor runs many of them in one process, sharing market-data feeds.

* Only this runner mutates the user's positions/orders. The API talks to it through the ``commands`` table.
* Trading state (running/paused/halted) is scoped per (mode, account) so paper state never leaks into live.
* Settings changes made in the dashboard are hot-reloaded between ticks (mode/account changes restart the bot).
* A lease check runs before every tick and before every order: a bot that lost its lease stops instead of
  risking two workers trading one account.
"""
import json
import logging
import time
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from ..data.candles import TF_SECONDS
from ..db import BotSettings, Command, SignalLog
from ..strategy.engine import latest_signal
from .live import ExecutionHalt
from .risk import RiskConfig
from .store import (Scope, kv_get, log_event, open_positions, skey, snapshot_equity, ukv_get, ukv_set)

log = logging.getLogger(__name__)
MAX_ERRORS = 5
COMMAND_TTL = 120          # seconds a non-safety command may wait before it is discarded
ACTIVE_ORDER_STATES = ("sent", "open", "pending", "partial", "unknown")


class LeaseLost(Exception):
    """This worker no longer owns the user's bot; stop without touching state."""


def _default_signal(sym, df, params, tf, htf):
    return latest_signal(df, params, tf, htf)


class Runner:
    def __init__(self, s, S, sc: Scope, client, broker, risk, params, products, alerter, engine,
                 symbols, signal_fn=None, lease_ok=None, settings_version=0):
        self.s, self.S, self.sc, self.client, self.broker, self.engine = s, S, sc, client, broker, engine
        self.risk, self.p, self.products, self.alerter = risk, params, products, alerter
        self.uid, self.mode, self.tf = sc.uid, sc.mode, s.trade_timeframe
        self.symbols = [x for x in symbols if x in products]
        self.signal_fn = signal_fn or _default_signal
        self.lease_ok = lease_ok or (lambda: True)
        self._settings_version = settings_version
        self.step = TF_SECONDS[self.tf]
        self.errors, self._seen, self._stop = 0, {}, False
        self._last_snap, self._prices, self._equity = 0.0, {}, 0.0
        self._stale_noted = self._halt_noted = False

    # ---------- keys / state ----------
    def _k(self, name):
        return skey(name, self.sc)

    def _get(self, key, default=None):
        return ukv_get(self.S, self.uid, key, default)

    def _set(self, key, value):
        ukv_set(self.S, self.uid, key, value)

    @property
    def state(self):
        return self._get(self._k("state"), "running")

    def stop(self):
        self._stop = True

    # ---------- lifecycle ----------
    def startup(self):
        log.info("bot startup user=%s scope=%s", self.uid, self.sc.key)
        self._set("engine_status", "starting")
        self._set("engine_stop_error", "")
        issues = self.broker.sync()
        state = self._get(self._k("state"))
        if self.mode == "live" and state != "halted":
            state = "paused"                     # live ALWAYS (re)starts paused; the owner resumes explicitly
        elif state in (None, "offline"):
            state = "running"                    # paper resumes management after an offline period
        self._set(self._k("state"), state)
        self._set("engine_status", "running" if self.engine.healthy() else "connection_lost")
        self._set("heartbeat", int(time.time()))
        label = "PAPER" if self.mode == "paper" else "LIVE"
        log_event(self.S, self.uid, "info", "start", f"bot started: {label}, state={state}")
        self.alerter.send(f"CryptoQuant started: {label}, state={state}")
        if issues:
            self._halt("; ".join(issues))

    def shutdown(self):
        self._set("engine_status", "stopped")
        self._set("heartbeat", 0)
        if self._get(self._k("state")) != "halted":
            self._set(self._k("state"), "offline")

    def next_wait(self) -> float:
        """Seconds to sleep: wake after each candle close, otherwise every poll_seconds."""
        t = min(self.s.poll_seconds, max(0.3, self.engine.next_close_in()))
        due = self.engine.next_due_in()
        if due is not None:
            t = min(t, max(0.2, due))
        return t

    def _halt(self, reason):
        self._set(self._k("state"), "halted")
        self._set(self._k("halt_reason"), reason)
        log_event(self.S, self.uid, "critical", "halt", reason)
        self.alerter.send(f"HALTED: {reason}")

    def _kill(self, reason):
        try:
            self.broker.flatten_all(self._prices, reason)
        except Exception as e:
            log.exception("flatten failed")
            self.alerter.send(f"CRITICAL: flatten failed: {e}. CHECK THE EXCHANGE NOW.")
        self._halt(reason)

    def _platform_halted(self) -> bool:
        return self.mode == "live" and kv_get(self.S, "halt_live", "") == "1"

    # ---------- settings hot reload ----------
    def reload_settings(self):
        with self.S() as db:
            b = db.get(BotSettings, self.uid)
            if b is None:
                raise LeaseLost()
            db.expunge(b)
        if b.version == self._settings_version:
            return
        syms = [x for x in (b.symbols or []) if x in self.products]
        held = {p.symbol for p in open_positions(self.S, self.sc)}
        self.symbols = syms + [x for x in held if x not in syms and x in self.products]
        cfg = RiskConfig.from_dict({**(self.s.risk or {}), **(b.risk or {})})
        self.risk.cfg = cfg
        self.broker.risk = cfg
        if self.mode == "live":
            self.broker.cap = float(b.live_capital_cap or 0)
            self.broker.set_products({x: self.products[x] for x in self.symbols})
        self.alerter.chat_id = b.telegram_chat_id or ""
        self._settings_version = b.version
        log_event(self.S, self.uid, "info", "settings", f"settings reloaded (v{b.version})")

    # ---------- command mailbox ----------
    def _finish(self, cmd_id, status, result):
        with self.S() as db:
            db.execute(update(Command).where(Command.id == cmd_id)
                       .values(status=status, result=result, done_at=int(time.time())))
            db.commit()

    def process_commands(self):
        with self.S() as db:
            rows = [(c.id, c.kind, dict(c.payload or {}), c.created_at) for c in db.scalars(
                select(Command).where(Command.user_id == self.uid, Command.status == "pending")
                .order_by(Command.id))]
        for cid, kind, payload, created in rows:
            if kind != "kill" and time.time() - created > COMMAND_TTL:
                self._finish(cid, "expired", {"message": "command expired before the bot could run it"})
                continue
            with self.S() as db:                              # claim it (another worker must never run it twice)
                n = db.execute(update(Command).where(Command.id == cid, Command.status == "pending")
                               .values(status="running")).rowcount
                db.commit()
            if n != 1:
                continue
            try:
                self._finish(cid, "done", self._exec(kind, payload))
            except LeaseLost:
                raise
            except Exception as e:
                log.exception("command %s failed (user %s)", kind, self.uid)
                self._finish(cid, "failed", {"message": str(e)[:300]})

    def _exit_mark(self, symbol):
        age = (self.engine.health().get("price_age") or {}).get(symbol)
        try:
            t = self.client.ticker(symbol)
            v = t.get("mark_price") or t.get("close") or t.get("last_price")
            if v is not None and float(v) > 0:
                return float(v)
        except Exception as e:
            log.warning("manual exit quote failed for %s: %s", symbol, e)
        cached = self._prices.get(symbol)
        if cached and age is not None and age <= 120:
            return float(cached)
        raise ValueError(f"A fresh price for {symbol} is unavailable; no close order was submitted.")

    def _close_one(self, pos):
        px = self._exit_mark(pos.symbol)
        if self.mode == "paper":
            result = self.broker.close_position(pos, px, reason="manual")
        else:
            result = self.broker.close_position(pos, mark_price=px)
        if result.get("status") == "closed":
            cooldown = max(0, int(self.s.manual_exit_cooldown_seconds or 0))
            if cooldown:
                self._set(f"manual_exit:{self.sc.key}:{pos.symbol}:{pos.side.upper()}", time.time() + cooldown)
        result.update(mode=self.mode, symbol=pos.symbol)
        return result

    def _exec(self, kind, payload):
        if kind == "pause":
            self._set(self._k("state"), "paused")
            log_event(self.S, self.uid, "warn", "pause", "paused from dashboard")
            return {"state": "paused"}
        if kind == "resume":
            if self._platform_halted():
                raise ValueError("Live trading is halted platform-wide by the operator; try again later.")
            self._set(self._k("state"), "running")
            self._set(self._k("halt_reason"), "")
            self._set(self._k("peak"), "")                  # drawdown baseline restarts on resume
            self.errors = 0
            log_event(self.S, self.uid, "info", "resume", "resumed from dashboard")
            return {"state": "running"}
        if kind == "kill":
            self._kill("manual kill switch")
            return {"state": "halted"}
        if kind == "close_position":
            pid = int(payload.get("position_id", 0))
            pos = next((p for p in open_positions(self.S, self.sc) if p.id == pid), None)
            if pos is None:
                return {"status": "already_closed", "position_id": pid, "message": "Position is no longer open."}
            return self._close_one(pos)
        if kind == "close_all":
            results = []
            for pos in open_positions(self.S, self.sc):
                try:
                    results.append(self._close_one(pos))
                except Exception as e:
                    results.append({"position_id": pos.id, "symbol": pos.symbol, "status": "failed",
                                    "message": str(e)[:200]})
            remaining = len(open_positions(self.S, self.sc))
            closed = sum(1 for r in results if r.get("status") == "closed")
            return {"mode": self.mode, "requested": len(results), "closed": closed, "remaining": remaining,
                    "status": "closed" if remaining == 0 else "partial", "results": results}
        if kind == "cancel_order":
            return self.broker.cancel_order(int(payload.get("order_id", 0)))
        raise ValueError(f"unknown command {kind!r}")

    # ---------- one iteration ----------
    def tick(self):
        now = time.time()
        if not self.lease_ok():
            raise LeaseLost()
        self._set("heartbeat", int(now))
        self.reload_settings()
        self.process_commands()
        if self._stop:
            return

        candles = {sym: self.engine.candles(sym) for sym in self.symbols}
        candles = {k: v for k, v in candles.items() if len(v)}
        if not candles:
            if not self._stale_noted:
                self._stale_noted = True
                log.warning("no market data for user %s; entries paused", self.uid)
                log_event(self.S, self.uid, "warn", "connection_lost", "no market data available; waiting for feed")
            return
        htfs = {sym: self.engine.candles(sym, self.p.htf_timeframe) for sym in candles} if self.p.use_htf else {}
        self._prices = {**self._prices, **self.engine.prices()}

        self.broker.manage(candles, self._prices)
        equity = self.broker.equity(self._prices)
        self._equity = equity
        peak = self._update_peak(equity)
        day_start = self._day_start(equity)

        if self.state != "halted" and self.risk.drawdown_breached(equity, peak):
            self._kill(f"max drawdown {self.risk.cfg.max_drawdown_halt:.0%} breached "
                       f"(equity {equity:.2f}, peak {peak:.2f})")
        if self.state == "running":
            if self._platform_halted():
                if not self._halt_noted:
                    self._halt_noted = True
                    log_event(self.S, self.uid, "warn", "platform_halt",
                              "live entries are paused platform-wide by the operator")
            elif self.engine.healthy():
                self._halt_noted = self._stale_noted = False
                for sym, df in candles.items():
                    self._process(sym, df, htfs.get(sym), equity, day_start)
            elif not self._stale_noted:
                self._stale_noted = True
                msg = "market data is stale: new entries paused until the feed recovers"
                log_event(self.S, self.uid, "warn", "stale_data", msg)
                self.alerter.send(msg)

        self._publish(equity, peak, day_start, now)

    # ---------- helpers ----------
    def _update_peak(self, equity):
        key = self._k("peak")
        try:
            peak = float(self._get(key) or 0)
        except ValueError:
            peak = 0.0
        if equity > peak:
            peak = equity
            self._set(key, peak)
        return peak

    def _day_start(self, equity):
        key = f"day_start:{self.sc.key}:{datetime.now(timezone.utc):%Y%m%d}"
        v = self._get(key)
        if v is None:
            self._set(key, equity)
            return equity
        return float(v)

    def _publish(self, equity, peak, day_start, now):
        pos = open_positions(self.S, self.sc)
        status = dict(equity=equity, peak=peak, day_pnl=equity - day_start,
                      drawdown=(equity / peak - 1) if peak else 0.0,
                      risk_exposure=(sum(p.risk_amt for p in pos) / equity) if equity > 0 else 0.0,
                      prices=self._prices, feed=self.engine.health(), ts=int(now))
        self._set(self._k("status"), json.dumps(status))
        if now - self._last_snap >= 60:
            snapshot_equity(self.S, self.sc, equity)
            self._last_snap = now

    def _claim(self, sym, sig):
        with self.S() as db:
            row = SignalLog(user_id=self.uid, account_id=self.sc.acct, mode=self.mode, symbol=sym,
                            timeframe=self.tf, ts=sig.ts, side=sig.side, entry=sig.entry, stop=sig.stop,
                            tp=sig.take_profit, action="pending", reason="")
            db.add(row)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                return None
            return row

    def _resolve(self, row, action, reason=""):
        row.action, row.reason = action, reason
        with self.S() as db:
            db.merge(row)
            db.commit()

    def _process(self, sym, df, htf, equity, day_start):
        last_ts = int(df.ts.iloc[-1]) if len(df) else 0
        if not last_ts or self._seen.get(sym) == last_ts:
            return
        self._seen[sym] = last_ts
        if len(df) < 250:
            return
        sig = self.signal_fn(sym, df, self.p, self.tf, htf)
        if sig is None:
            return
        row = self._claim(sym, sig)
        if row is None:                       # already handled (e.g. before a restart)
            return
        age = time.time() - (sig.ts + self.step)
        if age > self.s.max_signal_age_seconds:
            self._resolve(row, "skipped", f"stale signal ({age:.0f}s old)")
            return
        cooldown_key = f"manual_exit:{self.sc.key}:{sym}:{sig.side.upper()}"
        try:
            cooldown_until = float(self._get(cooldown_key, "0") or 0)
        except (TypeError, ValueError):
            cooldown_until = 0
        now = time.time()
        if cooldown_until > now:
            self._resolve(row, "suppressed", f"manual-exit cooldown ({cooldown_until - now:.0f}s remaining)")
            return
        elif cooldown_until:
            self._set(cooldown_key, "")
        product = self.products[sym]
        dec = self.risk.evaluate(sym, sig.side, sig.entry, sig.stop, sig.take_profit, equity,
                                 open_positions(self.S, self.sc), equity - day_start, day_start,
                                 product["contract_value"])
        if not dec.ok:
            self._resolve(row, "rejected", dec.reason)
            log_event(self.S, self.uid, "info", "rejected", f"{sym} {sig.side}: {dec.reason}")
            return
        if not self.lease_ok():
            self._resolve(row, "skipped", "worker lease lost")
            raise LeaseLost()
        try:
            pos = self.broker.open(sym, sig, dec, product, int(time.time()))
        except ExecutionHalt:
            self._resolve(row, "error", "execution halted")
            raise
        except Exception as e:
            self._resolve(row, "error", str(e)[:200])
            log_event(self.S, self.uid, "error", "open_failed", f"{sym}: {e}")
            return
        self._resolve(row, "opened" if pos else "failed", "; ".join(sig.reasons))

    # ---------- error policy used by the supervisor's loop ----------
    def run_tick_safely(self):
        """One tick with the bot-level error policy. Raises only LeaseLost."""
        try:
            self.tick()
            self.errors = 0
        except LeaseLost:
            raise
        except ExecutionHalt as e:
            self._halt(str(e))
        except Exception as e:
            self.errors += 1
            log.exception("tick failed (user %s, %d/%d)", self.uid, self.errors, MAX_ERRORS)
            log_event(self.S, self.uid, "error", "tick", str(e)[:300])
            if self.errors >= MAX_ERRORS and self.state == "running":
                self._halt(f"{MAX_ERRORS} consecutive errors: {e}")
