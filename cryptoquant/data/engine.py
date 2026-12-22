"""Market data engine: WebSocket for live updates, REST for history, confirmation and fallback.

  WebSocket  -> continuous prices + candle updates (fast)
  REST       -> startup history, confirmation of every closed candle, gap backfill, and
                full fallback polling whenever the socket is down or stale
  Strategy   -> only ever sees CLOSED candles (a WebSocket candle is held back until REST
                confirms it, or REST fails 3 times and we fall back to the socket's version)

Threading: the socket runs in its own thread and only mutates state under a lock.
All REST calls happen on the caller's thread inside maintain().
"""
import asyncio
import json
import logging
import threading
import time
from collections import Counter
from typing import Callable, Optional

import pandas as pd
import websockets

from .candles import TF_SECONDS, fetch_recent

log = logging.getLogger(__name__)

COLS = ["ts", "open", "high", "low", "close", "volume"]
CONFIRM_DELAY = 1.0        # wait this long after a bar closes before asking REST for its final values
CONFIRM_ATTEMPTS = 3


def _num(v) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        n = float(v)
        return n if n == n else None
    except (TypeError, ValueError):
        return None


def _secs(v) -> Optional[int]:
    n = _num(v)
    if n is None:
        return None
    if n > 1e14:
        return int(n / 1e6)      # microseconds
    if n > 1e11:
        return int(n / 1e3)      # milliseconds
    return int(n)


def _empty() -> pd.DataFrame:
    return pd.DataFrame({"ts": pd.Series(dtype="int64"),
                         **{c: pd.Series(dtype="float64") for c in COLS[1:]}})


class MarketDataEngine:
    def __init__(self, client, symbols, tf, htf=None, ws_url=None, stale_seconds=30, bars=450,
                 rest_poll_seconds=15, on_alert: Optional[Callable[[str], None]] = None,
                 clock=time.time, watchdog_interval=5.0):
        self.client, self.symbols, self.tf, self.ws_url = client, list(symbols), tf, ws_url
        self.tfs = [tf] + ([htf] if htf and htf != tf else [])
        self.keys = [(s, t) for s in self.symbols for t in self.tfs]
        self.stale, self.bars, self.rest_poll = stale_seconds, bars, rest_poll_seconds
        self.on_alert, self.clock, self.watchdog_interval = on_alert, clock, watchdog_interval

        self._lock = threading.RLock()
        self._closed = {k: _empty() for k in self.keys}
        self._forming: dict = {}        # key -> candle dict still in progress
        self._unconfirmed: dict = {}    # key -> candle that just closed, waiting for REST
        self._pending: dict = {}        # key -> {"due": t, "attempts": n}
        self._price: dict = {}          # symbol -> {"price", "ts", "src"}
        self._evt = threading.Event()
        self._lag_refresh: dict = {}
        self._was_ws_ok: Optional[bool] = None

        self.ws_connected = False
        self.last_msg = 0.0
        self.last_rest = 0.0
        self.reconnects = 0
        self.msg_counts: Counter = Counter()
        self.samples: dict = {}
        self._stop = False
        self._ws = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------------ lifecycle
    def start(self):
        self.bootstrap()
        if self.ws_url:
            self._thread = threading.Thread(target=self._run_loop, daemon=True, name="market-ws")
            self._thread.start()

    def stop(self):
        self._stop = True
        if self._loop and self._ws:
            try:
                asyncio.run_coroutine_threadsafe(self._ws.close(), self._loop)
            except Exception:
                pass

    def bootstrap(self):
        errors = 0
        for key in self.keys:
            try:
                self._refresh(key)
            except Exception as e:
                errors += 1
                log.warning("bootstrap %s failed: %s", key, e)
        if errors == len(self.keys):
            # Keep the runner alive through DNS/exchange outages. maintain() will
            # retry via the normal REST fallback path with bounded polling.
            log.warning("startup history unavailable for every symbol; runner will retry in background")

    # ------------------------------------------------------------------ REST
    def _merge(self, old: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
        df = new[COLS] if old.empty else pd.concat([old, new[COLS]], ignore_index=True)
        df = df.drop_duplicates("ts", keep="last").sort_values("ts")      # REST wins on duplicates
        df = df.tail(self.bars + 100).reset_index(drop=True)
        return df.astype({"ts": "int64", **{c: "float64" for c in COLS[1:]}})

    def _set_closed(self, key, df: pd.DataFrame):
        old = self._closed[key]
        old_last = int(old.ts.iloc[-1]) if len(old) else -1
        self._closed[key] = df
        if key[1] == self.tf and len(df) and int(df.ts.iloc[-1]) > old_last:
            self._evt.set()

    def _refresh(self, key):
        sym, tf = key
        raw = fetch_recent(self.client, sym, tf, self.bars)
        if raw.empty:
            raise RuntimeError(f"no candles returned for {sym} {tf}")
        now, step = self.clock(), TF_SECONDS[tf]
        closed, forming = raw[raw.ts + step <= now], raw[raw.ts + step > now]
        with self._lock:
            self._set_closed(key, self._merge(self._closed[key], closed))
            if len(forming):
                r = forming.iloc[-1]
                cur = self._forming.get(key)
                if cur is None or cur["ts"] < int(r.ts):
                    self._forming[key] = {"ts": int(r.ts), "open": float(r.open), "high": float(r.high),
                                          "low": float(r.low), "close": float(r.close), "volume": float(r.volume)}
            if tf == self.tf:
                p = self._price.get(sym)
                if p is None or p["src"] == "rest" or now - p["ts"] > 10:
                    self._price[sym] = {"price": float(raw.close.iloc[-1]), "ts": now, "src": "rest"}
            self.last_rest = now

    # ------------------------------------------------------------------ state machine (called by the bot)
    def maintain(self):
        """Call every loop iteration: time-based candle close, REST confirmation, fallback polling."""
        now = self.clock()
        with self._lock:
            for key, cur in list(self._forming.items()):
                if now >= cur["ts"] + TF_SECONDS[key[1]] + 1.0:       # bar is over even if no new tick came
                    self._forming.pop(key)
                    self._roll(key, cur)
            due = [k for k, p in self._pending.items() if p["due"] <= now]
        for key in due:
            self._confirm(key)
        self._fallback(now)

    def _queue(self, key):
        self._pending.setdefault(key, {"due": self.clock() + CONFIRM_DELAY, "attempts": 0})

    def _roll(self, key, cur):
        """A bar has closed: hold it back until REST confirms its final values."""
        self._unconfirmed[key] = cur
        self._queue(key)

    def _confirm(self, key):
        try:
            self._refresh(key)
            ok = True
        except Exception as e:
            ok = False
            log.warning("REST confirm failed for %s: %s", key, e)
        with self._lock:
            p = self._pending.get(key)
            if p is None:
                return
            un = self._unconfirmed.get(key)
            have = un is None or un["ts"] in set(self._closed[key].ts)
            if ok and have:
                self._unconfirmed.pop(key, None)
                self._pending.pop(key, None)
                self._evt.set()
                return
            p["attempts"] += 1
            p["due"] = self.clock() + CONFIRM_DELAY
            if p["attempts"] >= CONFIRM_ATTEMPTS:
                if un is not None:
                    log.warning("REST did not confirm %s candle %s; using WebSocket version", key, un["ts"])
                    row = pd.DataFrame([{**un}])[COLS]
                    self._set_closed(key, self._merge(self._closed[key], row))
                self._unconfirmed.pop(key, None)
                self._pending.pop(key, None)
                self._evt.set()

    def _fallback(self, now):
        ws_ok = self.ws_ok()
        if self.ws_url:
            if ws_ok:
                if self._was_ws_ok is False:
                    self._alert("Market data WebSocket restored")
                self._was_ws_ok = True
            elif self._was_ws_ok is True:
                self._alert("Market data WebSocket down or stale: using REST polling until it recovers")
                self._was_ws_ok = False
        if not ws_ok and now - self.last_rest >= self.rest_poll:
            for key in self.keys:
                try:
                    self._refresh(key)
                except Exception as e:
                    log.warning("REST fallback refresh failed for %s: %s", key, e)
            self.last_rest = now
            return
        # socket looks fine but a candle we should have is missing -> ask REST (rate limited)
        step = TF_SECONDS[self.tf]
        expected = int(now // step) * step - step
        for sym in self.symbols:
            key = (sym, self.tf)
            with self._lock:
                df = self._closed[key]
                last = int(df.ts.iloc[-1]) if len(df) else 0
                waiting = key in self._pending
            if last < expected and now > expected + step + 5 and not waiting \
                    and now - self._lag_refresh.get(key, 0) >= 10:
                self._lag_refresh[key] = now
                try:
                    self._refresh(key)
                except Exception as e:
                    log.warning("lag refresh failed for %s: %s", key, e)
        if ws_ok and now - self.last_rest >= 300:                       # periodic drift check
            for key in self.keys:
                try:
                    self._refresh(key)
                except Exception as e:
                    log.warning("periodic refresh failed for %s: %s", key, e)

    def _alert(self, text):
        log.warning(text)
        if self.on_alert:
            try:
                self.on_alert(text)
            except Exception:
                log.exception("alert callback failed")

    # ------------------------------------------------------------------ accessors
    def candles(self, symbol, tf=None) -> pd.DataFrame:
        """CLOSED candles only."""
        with self._lock:
            return self._closed[(symbol, tf or self.tf)].copy().reset_index(drop=True)

    def prices(self) -> dict:
        with self._lock:
            return {s: v["price"] for s, v in self._price.items()}

    def ws_ok(self) -> bool:
        return self.ws_connected and (self.clock() - self.last_msg) <= self.stale

    def healthy(self) -> bool:
        now, step = self.clock(), TF_SECONDS[self.tf]
        if not (self.ws_ok() or (self.last_rest and now - self.last_rest <= max(3 * self.rest_poll, 60))):
            return False
        with self._lock:
            for s in self.symbols:
                df = self._closed[(s, self.tf)]
                if df.empty or now - int(df.ts.iloc[-1]) > 2 * step + 90:
                    return False
        return True

    def health(self) -> dict:
        now = self.clock()
        with self._lock:
            ages = {s: round(now - v["ts"], 1) for s, v in self._price.items()}
            pending = len(self._pending)
        return dict(mode="ws" if self.ws_ok() else ("rest_fallback" if self.ws_url else "rest"),
                    ws_connected=self.ws_connected,
                    last_msg_age=round(now - self.last_msg, 1) if self.last_msg else None,
                    last_rest_age=round(now - self.last_rest, 1) if self.last_rest else None,
                    reconnects=self.reconnects, healthy=self.healthy(), price_age=ages, pending=pending)

    def next_close_in(self) -> float:
        step = TF_SECONDS[self.tf]
        return step - (self.clock() % step) + 1.2

    def next_due_in(self) -> Optional[float]:
        with self._lock:
            if not self._pending:
                return None
            return max(0.0, min(p["due"] for p in self._pending.values()) - self.clock())

    def wait(self, timeout: float) -> bool:
        """Sleep until a new closed candle is available or timeout."""
        fired = self._evt.wait(timeout)
        self._evt.clear()
        return fired

    # ------------------------------------------------------------------ WebSocket (own thread)
    def _on_raw(self, raw):
        try:
            m = json.loads(raw)
        except (ValueError, TypeError):
            return
        if not isinstance(m, dict):
            return
        typ = str(m.get("type", ""))
        self.msg_counts[typ] += 1
        if typ not in self.samples and len(self.samples) < 12:
            self.samples[typ] = str(raw)[:300]
        sym = m.get("symbol")
        if typ == "v2/ticker" and sym in self.symbols:
            p = _num(m.get("mark_price"))
            if p is None:
                p = _num(m.get("close"))
            if p is not None:
                with self._lock:
                    self._price[sym] = {"price": p, "ts": self.clock(), "src": "ws"}
        elif typ.startswith("candlestick_") and sym in self.symbols:
            key = (sym, typ[len("candlestick_"):])
            if key not in self._closed:
                return
            ts = _secs(m.get("candle_start_time", m.get("start_time", m.get("time"))))
            o, h, l, c = (_num(m.get(k)) for k in ("open", "high", "low", "close"))
            if ts is None or None in (o, h, l, c):
                return
            self._on_candle(key, {"ts": ts, "open": o, "high": h, "low": l, "close": c,
                                  "volume": _num(m.get("volume")) or 0.0})

    def _on_candle(self, key, c):
        step = TF_SECONDS[key[1]]
        with self._lock:
            cur = self._forming.get(key)
            if cur is None or c["ts"] == cur["ts"]:
                if cur is None:
                    df = self._closed[key]
                    last = int(df.ts.iloc[-1]) if len(df) else None
                    if last is not None and c["ts"] - last > step and key not in self._pending:
                        self._queue(key)                                  # missed bars: backfill via REST
                self._forming[key] = c
            elif c["ts"] > cur["ts"]:
                self._roll(key, cur)
                if c["ts"] - cur["ts"] > step:
                    self._queue(key)                                      # skipped bars
                self._forming[key] = c
            # older than the current bar: ignore

    def _subscribe_msg(self) -> str:
        channels = [{"name": "v2/ticker", "symbols": self.symbols}]
        channels += [{"name": f"candlestick_{t}", "symbols": self.symbols} for t in self.tfs]
        return json.dumps({"type": "subscribe", "payload": {"channels": channels}})

    def _run_loop(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._ws_main())

    async def _watchdog(self, ws):
        while True:
            await asyncio.sleep(self.watchdog_interval)
            if self.clock() - self.last_msg > self.stale:
                log.warning("no WebSocket data for >%ss; reconnecting", self.stale)
                await ws.close()
                return

    async def _ws_main(self):
        backoff = 1.0
        while not self._stop:
            try:
                async with websockets.connect(self.ws_url, ping_interval=20, ping_timeout=20,
                                              max_size=2 ** 22) as ws:
                    self._ws = ws
                    await ws.send(json.dumps({"type": "enable_heartbeat"}))
                    await ws.send(self._subscribe_msg())
                    self.last_msg = self.clock()
                    self.ws_connected = True
                    with self._lock:
                        self._forming.clear()                              # rebuild from the fresh stream
                        for key in self.keys:
                            self._queue(key)                               # backfill anything missed while down
                    backoff = 1.0
                    log.info("market WebSocket connected")
                    dog = asyncio.create_task(self._watchdog(ws))
                    try:
                        async for raw in ws:
                            self.last_msg = self.clock()
                            self._on_raw(raw)
                    finally:
                        dog.cancel()
            except Exception as e:
                log.warning("market WebSocket error: %s", e)
            finally:
                self.ws_connected = False
                self._ws = None
            if self._stop:
                break
            self.reconnects += 1
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)
