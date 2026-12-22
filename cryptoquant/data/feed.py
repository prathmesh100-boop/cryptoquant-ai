"""WebSocket market-data feed with auto-reconnect and stale-data detection."""
import asyncio
import json
import logging
import time

import websockets

log = logging.getLogger(__name__)


class MarketFeed:
    def __init__(self, ws_url, symbols, timeframes, on_message, alerter, stale_after=30):
        self.url, self.symbols, self.tfs = ws_url, symbols, timeframes
        self.on_message, self.alerter, self.stale_after = on_message, alerter, stale_after
        self.last_msg = time.time()

    def _subscribe_msg(self):
        channels = [{"name": f"candlestick_{tf}", "symbols": self.symbols} for tf in self.tfs]
        channels.append({"name": "v2/ticker", "symbols": self.symbols})
        return json.dumps({"type": "subscribe", "payload": {"channels": channels}})

    async def _watchdog(self, ws):
        alerted = False
        while True:
            await asyncio.sleep(5)
            age = time.time() - self.last_msg
            if age > self.stale_after:
                if not alerted:
                    self.alerter.send(f"Market data stale for {age:.0f}s, reconnecting")
                    alerted = True
                await ws.close()
                return
            alerted = False

    async def run(self):
        backoff = 1
        while True:
            try:
                async with websockets.connect(self.url, ping_interval=20) as ws:
                    await ws.send(self._subscribe_msg())
                    self.last_msg, backoff = time.time(), 1
                    log.info("feed connected")
                    dog = asyncio.create_task(self._watchdog(ws))
                    try:
                        async for raw in ws:
                            self.last_msg = time.time()
                            await self.on_message(json.loads(raw))
                    finally:
                        dog.cancel()
            except Exception as e:
                log.warning("feed error: %s; reconnect in %ss", e, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)
