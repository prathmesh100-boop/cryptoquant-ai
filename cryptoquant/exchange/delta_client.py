"""Delta Exchange REST client: signing, retries, rate-limit backoff.

Signature (per Delta docs, verify against current version):
  HMAC-SHA256(secret, method + timestamp + path + query_string + body)
Headers: api-key, timestamp, signature.
"""
import hashlib
import hmac
import json
import logging
import time
from typing import Optional
from urllib.parse import urlencode

import requests

log = logging.getLogger(__name__)


class DeltaAPIError(Exception):
    pass


class DeltaNetworkError(DeltaAPIError):
    """An idempotent API request exhausted retries due to connectivity/server errors."""


class AmbiguousOrderError(DeltaAPIError):
    """A state-changing request may or may not have reached the exchange. Never blindly retry."""


def sign(secret: str, method: str, timestamp: str, path: str,
         query: str = "", body: str = "") -> str:
    msg = method + timestamp + path + query + body
    return hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest()


class DeltaClient:
    def __init__(self, base_url: str, api_key: str = "", api_secret: str = "",
                 timeout: int = 10, max_retries: int = 4):
        self.base_url, self.key, self.secret = base_url, api_key, api_secret
        self.timeout, self.max_retries = timeout, max_retries
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "cryptoquant-bot/0.1"

    def _request(self, method: str, path: str, params: Optional[dict] = None,
                 payload: Optional[dict] = None, auth: bool = False, idempotent: bool = True):
        query = ("?" + urlencode(params)) if params else ""
        body = json.dumps(payload, separators=(",", ":")) if payload else ""
        last_network_error = False
        for attempt in range(self.max_retries):
            headers = {"Content-Type": "application/json", "Accept": "application/json"}
            if auth:
                if not (self.key and self.secret):
                    raise DeltaAPIError("API credentials required")
                ts = str(int(time.time()))          # fresh per attempt (clock-sensitive)
                headers.update({"api-key": self.key, "timestamp": ts,
                                "signature": sign(self.secret, method, ts, path, query, body)})
            try:
                r = self.session.request(method, self.base_url + path + query,
                                         data=body or None, headers=headers,
                                         timeout=self.timeout)
            except requests.RequestException as e:
                last_network_error = True
                log.warning("network error %s (attempt %d)", e, attempt + 1)
                if not idempotent:
                    raise AmbiguousOrderError(f"network error on {method} {path}: {e}")
                time.sleep(2 ** attempt)
                continue
            if r.status_code >= 500 and not idempotent:
                raise AmbiguousOrderError(f"{r.status_code} on {method} {path}: {r.text}")
            if r.status_code == 429 or r.status_code >= 500:
                last_network_error = True
                wait = float(r.headers.get("X-RATE-LIMIT-RESET", 0)) / 1000 or 2 ** attempt
                log.warning("status %s, backing off %.1fs", r.status_code, wait)
                time.sleep(min(wait, 30))
                continue
            if r.status_code >= 400:
                raise DeltaAPIError(f"{r.status_code}: {r.text}")
            data = r.json()
            if data.get("success") is False:
                raise DeltaAPIError(str(data))
            return data
        error = DeltaNetworkError if last_network_error else DeltaAPIError
        raise error(f"{method} {path} failed after {self.max_retries} attempts")

    # ---- public ----
    def products(self):
        return self._request("GET", "/v2/products")["result"]

    def ticker(self, symbol: str):
        return self._request("GET", f"/v2/tickers/{symbol}")["result"]

    def candles(self, symbol: str, resolution: str, start: int, end: int):
        return self._request("GET", "/v2/history/candles",
                             params={"symbol": symbol, "resolution": resolution,
                                     "start": start, "end": end})["result"]

    # ---- private (read-only in Phase 1) ----
    def wallet_balances(self):
        return self._request("GET", "/v2/wallet/balances", auth=True)["result"]

    def positions(self):
        return self._request("GET", "/v2/positions/margined", auth=True)["result"]

    def open_orders(self):
        return self._request("GET", "/v2/orders", auth=True)["result"]

    # ---- instruments ----
    def product_map(self, symbols, strict=True):
        """symbol -> product details. strict=False returns only the symbols this exchange lists."""
        want, out = set(symbols), {}
        for p in self.products():
            if p.get("symbol") in want:
                out[p["symbol"]] = dict(
                    id=int(p["id"]), symbol=p["symbol"],
                    contract_value=float(p["contract_value"]), tick_size=float(p["tick_size"]),
                    settling=(p.get("settling_asset") or {}).get("symbol", ""),
                    contract_type=p.get("contract_type", ""))
        missing = want - set(out)
        if missing and strict:
            raise DeltaAPIError(f"symbols not found on this exchange: {sorted(missing)}")
        return out

    # ---- trading (auth) ----
    def set_leverage(self, product_id: int, leverage):
        return self._request("POST", f"/v2/products/{product_id}/orders/leverage",
                             payload={"leverage": str(leverage)}, auth=True, idempotent=False)

    def place_order(self, product_id, size, side, order_type="market_order", limit_price=None,
                    stop_price=None, stop_order_type=None, reduce_only=False,
                    client_order_id=None, time_in_force=None):
        payload = {"product_id": int(product_id), "size": int(size), "side": side,
                   "order_type": order_type}
        if limit_price is not None:
            payload["limit_price"] = str(limit_price)
        if stop_price is not None:
            payload["stop_price"] = str(stop_price)
        if stop_order_type:
            payload["stop_order_type"] = stop_order_type
        if reduce_only:
            payload["reduce_only"] = "true"
        if client_order_id:
            payload["client_order_id"] = client_order_id
        if time_in_force:
            payload["time_in_force"] = time_in_force
        return self._request("POST", "/v2/orders", payload=payload, auth=True,
                             idempotent=False)["result"]

    def cancel_order(self, product_id, order_id):
        return self._request("DELETE", "/v2/orders",
                             payload={"id": int(order_id), "product_id": int(product_id)},
                             auth=True)

    def get_orders(self, product_id=None):
        params = {"product_id": int(product_id)} if product_id else None
        return self._request("GET", "/v2/orders", params=params, auth=True)["result"]

    def fills(self, product_id, page_size=50):
        return self._request("GET", "/v2/fills", params={"product_ids": int(product_id),
                             "page_size": page_size}, auth=True)["result"]
