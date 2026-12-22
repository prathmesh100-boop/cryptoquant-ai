import asyncio
import json
import threading
import time

import pytest
import websockets

from cryptoquant.data.engine import MarketDataEngine

STEP = 900
B = 900 * 2_000_000                 # an aligned bar start


class Clock:
    def __init__(self, t): self.t = t
    def __call__(self): return self.t


class RestClient:
    """Fake REST: serves candles ending at `forming_ts`; `closed_through` is the last CLOSED bar it knows."""
    def __init__(self, forming_ts, n=300, fail=False):
        self.forming_ts, self.n, self.fail, self.calls = forming_ts, n, fail, 0
        self.override = {}

    def candles(self, symbol, resolution, start, end):
        self.calls += 1
        if self.fail:
            raise RuntimeError("rest down")
        rows = []
        for i in range(self.n, -1, -1):
            ts = self.forming_ts - i * STEP
            r = dict(time=ts, open=100.0, high=101.0, low=99.0, close=100.0, volume=10.0)
            r.update(self.override.get(ts, {}))
            rows.append(r)
        return rows


def candle_msg(ts, close=101.0, tf="15m", sym="BTCUSD"):
    return json.dumps({"type": f"candlestick_{tf}", "symbol": sym, "candle_start_time": ts * 1_000_000,
                       "open": "100", "high": "102", "low": "99", "close": str(close), "volume": "5"})


def make(clock, client=None, **kw):
    client = client or RestClient(B)
    e = MarketDataEngine(client, ["BTCUSD"], "15m", clock=clock, **kw)
    e.bootstrap()
    return e, client


def test_bootstrap_exposes_only_closed_candles():
    clock = Clock(B + 100)
    e, _ = make(clock)
    df = e.candles("BTCUSD")
    assert int(df.ts.iloc[-1]) == B - STEP and len(df) == 300
    assert e.prices()["BTCUSD"] == 100.0


def test_ticker_and_microsecond_candle_parsing():
    e, _ = make(Clock(B + 100))
    e._on_raw(json.dumps({"type": "v2/ticker", "symbol": "BTCUSD", "mark_price": "61234.5"}))
    assert e.prices()["BTCUSD"] == 61234.5
    e._on_raw("not json"); e._on_raw(json.dumps({"type": "heartbeat"}))
    assert e.msg_counts["v2/ticker"] == 1 and e.msg_counts["heartbeat"] == 1


def test_ws_rollover_is_held_back_until_rest_confirms():
    clock = Clock(B + 100)
    e, client = make(clock)
    e._on_raw(candle_msg(B, close=101))                       # still forming
    clock.t = B + STEP + 5
    e._on_raw(candle_msg(B + STEP, close=100))                # new bar started -> bar B closed
    assert int(e.candles("BTCUSD").ts.iloc[-1]) == B - STEP   # NOT exposed yet
    client.forming_ts = B + STEP
    client.override = {B: dict(close=105.5, volume=77.0)}     # REST has the final values
    clock.t = B + STEP + 7
    e.maintain()
    last = e.candles("BTCUSD").iloc[-1]
    assert int(last.ts) == B and last.close == 105.5 and last.volume == 77.0   # REST wins
    assert e.wait(0.01) is True and not e._pending


def test_falls_back_to_websocket_candle_if_rest_never_confirms():
    clock = Clock(B + 100)
    e, client = make(clock)
    e._on_raw(candle_msg(B, close=103.3))
    clock.t = B + STEP + 2
    e._on_raw(candle_msg(B + STEP))
    client.fail = True                                        # REST is down
    for _ in range(4):
        clock.t += 1.5
        e.maintain()
    last = e.candles("BTCUSD").iloc[-1]
    assert int(last.ts) == B and last.close == 103.3 and not e._pending


def test_time_based_close_when_no_new_tick_arrives():
    clock = Clock(B + 100)
    client = RestClient(B)
    e = MarketDataEngine(client, ["BTCUSD"], "15m", ws_url="ws://unused", clock=clock)
    e.bootstrap()
    e.ws_connected = True                                     # healthy socket, but no tick for the new bar yet
    clock.t = B + STEP + 1.5
    e.last_msg = e.last_rest = clock.t
    e.maintain()                                              # bar B is over; confirmation queued
    assert int(e.candles("BTCUSD").ts.iloc[-1]) == B - STEP   # held back until REST confirms
    client.forming_ts = B + STEP
    clock.t += 1.5
    e.last_msg = clock.t
    e.maintain()
    assert int(e.candles("BTCUSD").ts.iloc[-1]) == B


def test_gap_is_backfilled_from_rest():
    clock = Clock(B + 3 * STEP + 100)
    client = RestClient(B)
    e, _ = make(clock, client)
    client.forming_ts = B + 3 * STEP
    e._on_raw(candle_msg(B + 3 * STEP))                       # we missed two whole bars
    assert e._pending
    clock.t += 2
    e.maintain()
    ts = list(e.candles("BTCUSD").ts)
    assert B + STEP in ts and B + 2 * STEP in ts


def test_stale_socket_switches_to_rest_polling_and_alerts():
    clock = Clock(B + 100)
    alerts = []
    client = RestClient(B)
    e = MarketDataEngine(client, ["BTCUSD"], "15m", ws_url="ws://unused", clock=clock,
                         stale_seconds=30, rest_poll_seconds=15, on_alert=alerts.append)
    e.bootstrap()
    e.ws_connected, e.last_msg = True, clock.t
    e.maintain()
    assert e.health()["mode"] == "ws" and not alerts
    calls = client.calls
    clock.t += 31                                             # silence longer than stale_seconds
    e.maintain()
    assert e.health()["mode"] == "rest_fallback" and client.calls > calls
    assert any("down or stale" in a for a in alerts)
    e.last_msg = clock.t                                      # socket recovers
    e.maintain()
    assert any("restored" in a for a in alerts)


def test_healthy_requires_fresh_source_and_recent_candles():
    clock = Clock(B + 100)
    e, _ = make(clock)
    assert e.healthy()
    clock.t += 3600
    assert not e.healthy()


def test_startup_network_failure_keeps_engine_available_for_retries(monkeypatch):
    import cryptoquant.data.engine as engine_module
    calls = []

    def unavailable(*args, **kwargs):
        calls.append(1)
        raise OSError("DNS lookup failed")

    monkeypatch.setattr(engine_module, "fetch_recent", unavailable)
    e = MarketDataEngine(object(), ["BTCUSD"], "15m", ws_url=None, clock=Clock(B + 100))
    e.bootstrap()
    assert len(calls) == 1
    assert e.candles("BTCUSD").empty
    # Failure is retried by maintenance without escaping to terminate the runner.
    e.maintain()
    assert len(calls) == 2


# ---------- real sockets: reconnect + heartbeat + stale detection ----------
class Server:
    def __init__(self):
        self.received, self.conns = [], 0
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        self.port = 0

    async def handler(self, ws):
        self.conns += 1
        n = self.conns

        async def reader():
            async for m in ws:
                self.received.append(json.loads(m))
        task = asyncio.create_task(reader())
        try:
            price = {1: "123.4", 2: "124.5"}.get(n, "125.5")
            for _ in range(3):
                await ws.send(json.dumps({"type": "v2/ticker", "symbol": "BTCUSD", "mark_price": price}))
                await asyncio.sleep(0.05)
            if n == 1:
                return                                        # server drops the connection -> client must reconnect
            await asyncio.sleep(30)                           # n>=2: go silent -> client must detect staleness
        finally:
            task.cancel()

    def run(self):
        asyncio.set_event_loop(self.loop)

        async def main():
            async with websockets.serve(self.handler, "127.0.0.1", 0) as srv:
                self.port = srv.sockets[0].getsockname()[1]
                self.ready.set()
                await asyncio.sleep(60)
        try:
            self.loop.run_until_complete(main())
        except Exception:
            pass


def wait_for(cond, timeout=8.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_real_socket_reconnects_resubscribes_and_detects_staleness():
    srv = Server()
    threading.Thread(target=srv.run, daemon=True).start()
    assert srv.ready.wait(5)
    now = int(time.time())
    client = RestClient(now // STEP * STEP)
    e = MarketDataEngine(client, ["BTCUSD"], "15m", ws_url=f"ws://127.0.0.1:{srv.port}",
                         stale_seconds=1.0, watchdog_interval=0.2, rest_poll_seconds=1)
    try:
        e.start()
        assert wait_for(lambda: e.prices().get("BTCUSD") == 123.4), "no live price from socket #1"
        assert wait_for(lambda: e.prices().get("BTCUSD") == 124.5), "did not reconnect after server drop"
        assert e.reconnects >= 1
        assert wait_for(lambda: e.prices().get("BTCUSD") == 125.5), "did not recover from a silent (stale) socket"
        assert e.reconnects >= 2 and srv.conns >= 3
        subs = [m for m in srv.received if m.get("type") == "subscribe"]
        assert len(subs) >= 3                                 # re-subscribed on every reconnect
        names = [c["name"] for c in subs[0]["payload"]["channels"]]
        assert "v2/ticker" in names and "candlestick_15m" in names
        assert any(m.get("type") == "enable_heartbeat" for m in srv.received)
    finally:
        e.stop()
