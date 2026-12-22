"""Live / testnet execution on Delta Exchange.

Safety rules:
  1. Every entry gets an exchange-side reduce-only stop immediately. If the stop cannot be
     placed, the position is flattened and the bot halts.
  2. Order IDs are deterministic per signal; state-changing calls are never blindly retried.
  3. The exchange is the source of truth: positions are reconciled with it on every tick.
"""
import logging
import time

from ..data.candles import TF_SECONDS  # noqa: F401  (kept for callers)
from ..db import Order, Position, Trade
from sqlalchemy import or_, select
from ..exchange.delta_client import AmbiguousOrderError, DeltaAPIError
from ..strategy import indicators as ind
from .paper import fmt_price
from .risk import sgn, trail_stop
from .store import Scope, log_event, open_positions

log = logging.getLogger(__name__)


def _b36(n: int) -> str:
    digits, out = "0123456789abcdefghijklmnopqrstuvwxyz", ""
    n = int(n)
    while True:
        n, r = divmod(n, 36)
        out = digits[r] + out
        if n == 0:
            return out


class ExecutionHalt(Exception):
    """Something unsafe happened; the runner must stop trading."""


class LiveBroker:
    mode = "live"

    def __init__(self, client, S, sc: Scope, products, risk_cfg, alerter, taker_fee=0.0005,
                 capital_cap=0.0, sleep=time.sleep):
        if sc.mode != "live" or not sc.acct:
            raise ValueError("LiveBroker needs a live scope bound to an exchange account")
        self.client, self.S, self.sc, self.products, self.risk = client, S, sc, products, risk_cfg
        self.alerter, self.taker_fee, self.cap, self.sleep = alerter, taker_fee, capital_cap, sleep
        self.by_id = {p["id"]: p for p in products.values()}
        self.uid, self.acct = sc.uid, sc.acct
        self._u36 = _b36(sc.uid)

    def set_products(self, products):
        self.products = products
        self.by_id = {p["id"]: p for p in products.values()}

    def _cid(self, ts, pid, suffix):
        """Client order ids embed the user id so they are globally unique in our DB (exchange allows <=32 chars)."""
        return f"cq{self._u36}x{ts}{pid}{suffix}"

    # ---------- helpers ----------
    def _exchange_positions(self) -> dict:
        out = {}
        for p in self.client.positions() or []:
            try:
                out[int(p["product_id"])] = p
            except (KeyError, TypeError, ValueError):
                continue
        return out

    @staticmethod
    def _size(p) -> float:
        return float((p or {}).get("size") or 0)

    def _order_row(self, cid, symbol, side, size, price, kind, status="sent", ex_id=None):
        with self.S() as db:
            db.add(Order(user_id=self.uid, account_id=self.acct, client_order_id=cid, exchange_order_id=ex_id,
                         symbol=symbol, side=side, size=size, price=price, status=status, kind=kind,
                         mode="live", created_at=int(time.time())))
            db.commit()

    def _set_order_state(self, cid, status, exchange_id=None):
        with self.S() as db:
            row = db.scalar(select(Order).where(Order.client_order_id == cid, Order.user_id == self.uid))
            if row:
                row.status = status
                if exchange_id:
                    row.exchange_order_id = str(exchange_id)
                db.commit()

    def _cancel_position_protection(self, pos):
        """Cancel only this position's linked SL/TP after the position is confirmed flat."""
        for oid in (pos.stop_order_id, pos.tp_order_id):
            if not oid:
                continue
            try:
                self.client.cancel_order(pos.product_id, oid)
                with self.S() as db:
                    row = db.scalar(select(Order).where(Order.exchange_order_id == str(oid), Order.user_id == self.uid))
                    if row:
                        row.status = "cancelled"
                        db.commit()
            except Exception as e:
                # Reduce-only protections cannot reverse a flat position. Keep a visible
                # warning if cleanup is unavailable rather than claiming cancellation.
                log.warning("position protection cancel failed for %s: %s", oid, e)
                log_event(self.S, self.uid, "warn", "protection_cancel_failed",
                          f"{pos.symbol}: protective order {oid} may remain on exchange: {e}")

    def _find_order(self, pid, cid):
        for o in self.client.get_orders(pid) or []:
            if o.get("client_order_id") == cid:
                return str(o["id"])
        return None

    def _cancel_all(self, pid):
        try:
            for o in self.client.get_orders(pid) or []:
                try:
                    self.client.cancel_order(pid, o["id"])
                except DeltaAPIError as e:
                    log.warning("cancel %s failed: %s", o.get("id"), e)
        except DeltaAPIError as e:
            log.warning("could not list orders for cancel: %s", e)

    def _manual_close_orders(self, db, position_id):
        """This position's manual-close orders only: 'cqmanual7' and 'cqmanual7-N', never 'cqmanual70'."""
        base = f"cqmanual{position_id}"
        return list(db.scalars(select(Order).where(
            Order.user_id == self.uid,
            or_(Order.client_order_id == base, Order.client_order_id.like(base + "-%"))).order_by(Order.id)))

    def close_position(self, pos, mark_price=None, wait_seconds=6.0):
        """Submit one idempotent reduce-only close and reconcile against exchange position state."""
        with self.S() as db:
            current = db.get(Position, pos.id)
            if (current is None or current.user_id != self.uid or current.mode != "live"
                    or current.status != "open"):
                raise ValueError("LIVE position is no longer open")
            db.expunge(current)
            close_orders = self._manual_close_orders(db, current.id)
            close_order = close_orders[-1] if close_orders else None
            if close_order and close_order.status in ("rejected", "cancelled"):
                cid = f"cqmanual{current.id}-{len(close_orders) + 1}"
                close_state = close_exchange_id = None
            elif close_order:
                cid = close_order.client_order_id
                close_state = close_order.status
                close_exchange_id = close_order.exchange_order_id
            else:
                cid = f"cqmanual{current.id}"
                close_state = close_exchange_id = None

        pid = current.product_id
        actual = self._exchange_positions().get(pid)
        signed_size = self._size(actual)
        if signed_size == 0:
            self._finalize(current, {current.symbol: mark_price or current.entry}, reason="manual")
            return {"status": "closed", "position_id": current.id, "remaining_contracts": 0}
        if close_state == "filled":
            raise DeltaAPIError("The prior close order is filled but the exchange still reports an open position; reconcile it before another close.")
        expected_sign = 1 if current.side == "LONG" else -1
        if signed_size * expected_sign <= 0:
            raise DeltaAPIError("Exchange position side does not match the tracked position; no close order was sent.")
        if abs(signed_size) > current.contracts:
            raise DeltaAPIError("Exchange size exceeds the tracked position; no close order was sent to avoid touching untracked exposure.")

        # Existing uncertain/open close orders must be reconciled, never blindly resubmitted.
        if close_state in ("sent", "open", "pending", "partial", "unknown"):
            exchange_orders = self.client.get_orders(pid) or []
            remote = next((o for o in exchange_orders if str(o.get("client_order_id")) == cid
                           or (close_exchange_id and str(o.get("id")) == str(close_exchange_id))), None)
            if remote:
                close_exchange_id = str(remote.get("id") or close_exchange_id or "")
                remote_state = str(remote.get("state") or remote.get("status") or "open").lower()
                still_partial = close_state == "partial" or abs(signed_size) < current.contracts
                self._set_order_state(cid, "partial" if still_partial else "open", close_exchange_id)
                return {"status": "partial" if still_partial else "pending",
                        "position_id": current.id, "remaining_contracts": abs(signed_size),
                        "order_state": remote_state, "exchange_order_id": close_exchange_id}
            # If the order cannot be found but the position remains, the earlier result is
            # ambiguous. Do not submit another market order under a new id.
            if close_state == "unknown":
                raise DeltaAPIError("Previous close order outcome is still unknown; verify the exchange before retrying.")
            if close_state in ("sent", "open", "pending"):
                raise DeltaAPIError("Previous close order is not confirmed complete; refresh exchange order status before retrying.")
            if close_state == "partial":
                # Delta's open-orders list omits terminal partial fills. A successful
                # list response plus current exchange position size confirms this order
                # is no longer active; retry only the remaining exchange-reported size
                # under a new id. The order remains reduce-only as a final reversal guard.
                with self.S() as db:
                    prior_count = len(self._manual_close_orders(db, current.id))
                cid = f"cqmanual{current.id}-{prior_count + 1}"
                close_state = close_exchange_id = None

        qty = int(abs(signed_size))
        side = "sell" if signed_size > 0 else "buy"
        if not close_state:
            self._order_row(cid, current.symbol, side, qty, None, "close", status="sent")
        try:
            response = self.client.place_order(pid, qty, side, "market_order", reduce_only=True,
                                               client_order_id=cid)
        except AmbiguousOrderError as e:
            remote = next((o for o in (self.client.get_orders(pid) or [])
                           if str(o.get("client_order_id")) == cid), None)
            ex_id = str(remote.get("id")) if remote and remote.get("id") is not None else None
            self._set_order_state(cid, "unknown", ex_id)
            raise DeltaAPIError(f"Close submission result is ambiguous; no duplicate was sent. Reconcile exchange order {ex_id or cid} before retrying.") from e
        except DeltaAPIError as e:
            self._set_order_state(cid, "rejected")
            log_event(self.S, self.uid, "error", "manual_close_rejected", f"{current.symbol}: {e}")
            raise
        exchange_id = str(response.get("id")) if response.get("id") is not None else None
        response_state = str(response.get("state") or response.get("status") or "").lower()
        if response_state in ("rejected", "cancelled", "canceled", "error"):
            self._set_order_state(cid, "rejected", exchange_id)
            raise DeltaAPIError(f"Exchange rejected manual close order: {response_state}")
        self._set_order_state(cid, "open", exchange_id)

        def finalize_manual():
            with self.S() as db:
                current_orders = self._manual_close_orders(db, current.id)
            order_ids = [str(o.exchange_order_id) for o in current_orders if o.exchange_order_id]
            original_contracts = int(current_orders[0].size) if current_orders else current.contracts
            per_contract = current.units / current.contracts if current.contracts else 0.0
            current.contracts = original_contracts
            if per_contract:
                current.units = original_contracts * per_contract
            self._finalize(current, {current.symbol: mark_price or current.entry},
                           order_ids=order_ids, reason="manual")

        deadline = time.monotonic() + wait_seconds
        remaining = signed_size
        while time.monotonic() < deadline:
            remaining = self._size(self._exchange_positions().get(pid))
            if remaining == 0:
                self._set_order_state(cid, "filled", exchange_id)
                finalize_manual()
                return {"status": "closed", "position_id": current.id, "remaining_contracts": 0,
                        "exchange_order_id": exchange_id}
            if abs(remaining) < abs(signed_size):
                break
            self.sleep(0.5)
        remaining = self._size(self._exchange_positions().get(pid))
        if remaining == 0:
            self._set_order_state(cid, "filled", exchange_id)
            finalize_manual()
            return {"status": "closed", "position_id": current.id, "remaining_contracts": 0,
                    "exchange_order_id": exchange_id}
        current.contracts = int(abs(remaining))
        contract_value = (self.by_id.get(pid) or {}).get("contract_value")
        if contract_value is None and current.contracts:
            contract_value = current.units / current.contracts
        if contract_value is not None:
            current.units = current.contracts * contract_value
        with self.S() as db:
            db.merge(current)
            db.commit()
        self._set_order_state(cid, "partial" if abs(remaining) < abs(signed_size) else "open", exchange_id)
        return {"status": "partial", "position_id": current.id,
                "remaining_contracts": abs(remaining), "exchange_order_id": exchange_id,
                "order_state": "partial" if abs(remaining) < abs(signed_size) else "open"}

    # ---------- account ----------
    def equity(self, prices) -> float:
        asset = next(iter(self.products.values()))["settling"]
        bal = 0.0
        for b in self.client.wallet_balances() or []:
            if b.get("asset_symbol") == asset:
                bal = float(b.get("balance") or 0)
        unreal = sum(sgn(p.side) * (prices.get(p.symbol, p.entry) - p.entry) * p.units
                     for p in open_positions(self.S, self.sc))
        eq = bal + unreal
        return min(eq, self.cap) if self.cap > 0 else eq

    def sync(self) -> list:
        """Startup check. Returns problems that require a human."""
        ex, issues = self._exchange_positions(), []
        tracked = {p.product_id for p in open_positions(self.S, self.sc)}
        for sym, pr in self.products.items():
            if abs(self._size(ex.get(pr["id"]))) > 0 and pr["id"] not in tracked:
                issues.append(f"untracked exchange position on {sym}")
        return issues

    # ---------- entry ----------
    def open(self, symbol, sig, dec, product, now_ts):
        s, pid = sgn(sig.side), product["id"]
        side, opp, tick = ("buy", "sell", product["tick_size"]) if s == 1 else ("sell", "buy", product["tick_size"])
        try:
            self.client.set_leverage(pid, int(self.risk.leverage))
        except Exception as e:  # leverage may already be set; not fatal
            log.warning("set_leverage failed: %s", e)

        base = self._cid(sig.ts, pid, "")
        cid_e = base + "e"
        self._order_row(cid_e, symbol, side, dec.contracts, None, "entry")
        entry_order_id = None
        try:
            entry_response = self.client.place_order(pid, dec.contracts, side, "market_order", client_order_id=cid_e)
            entry_order_id = entry_response.get("id") if isinstance(entry_response, dict) else None
        except AmbiguousOrderError as e:
            log.warning("entry result unknown (%s); checking position", e)
        except DeltaAPIError as e:
            log.error("entry rejected: %s", e)
            log_event(self.S, self.uid, "error", "entry_failed", f"{symbol}: {e}")
            return None

        got = None
        for _ in range(8):
            got = self._exchange_positions().get(pid)
            if got and self._size(got) * s > 0:
                break
            got = None
            self.sleep(1)
        if got is None:
            log_event(self.S, self.uid, "error", "entry_unconfirmed", f"{symbol}: no position after entry order")
            self.alerter.send(f"WARNING: entry for {symbol} unconfirmed. Check the exchange.")
            return None

        self._set_order_state(cid_e, "filled", entry_order_id)

        size = int(abs(self._size(got)))
        entry = float(got.get("entry_price") or sig.entry)
        if s * (entry - sig.stop) <= 0:
            self._flatten_product(pid, symbol, "entry beyond stop")
            return None

        # --- protective stop: mandatory ---
        cid_s = base + "s"
        try:
            stop_id = self._place_stop(pid, symbol, opp, size, fmt_price(sig.stop, tick), cid_s)
        except Exception as e:
            self.alerter.send(f"CRITICAL: stop placement failed for {symbol} ({e}). Flattening.")
            log_event(self.S, self.uid, "critical", "stop_failed", f"{symbol}: {e}")
            self._flatten_product(pid, symbol, "stop placement failed")
            raise ExecutionHalt(f"stop placement failed on {symbol}")
        tp_id = None
        try:
            cid_t = base + "t"
            r = self.client.place_order(pid, size, opp, "limit_order", limit_price=fmt_price(sig.take_profit, tick),
                                        reduce_only=True, client_order_id=cid_t, time_in_force="gtc")
            tp_id = str(r.get("id"))
            self._order_row(cid_t, symbol, opp, size, sig.take_profit, "tp", status="open", ex_id=tp_id)
        except Exception as e:
            self.alerter.send(f"WARNING: take-profit not placed for {symbol}: {e} (stop is active)")
            log_event(self.S, self.uid, "warn", "tp_failed", f"{symbol}: {e}")

        units = size * product["contract_value"]
        pos = Position(user_id=self.uid, account_id=self.acct, mode="live", symbol=symbol, product_id=pid, side=sig.side, units=units,
                       contracts=size, entry=entry, stop=sig.stop, initial_stop=sig.stop,
                       tp=sig.take_profit, liq=dec.liq, margin=units * entry / self.risk.leverage,
                       risk_amt=units * s * (entry - sig.stop), entry_fee=units * entry * self.taker_fee,
                       funding=0.0, entry_ts=int(now_ts), signal_ts=sig.ts, checked_ts=sig.ts,
                       status="open", stop_order_id=stop_id, tp_order_id=tp_id)
        with self.S() as db:
            db.add(pos)
            db.commit()
        msg = (f"[LIVE] OPEN {sig.side} {symbol} {size} contracts @ {entry} "
               f"SL {sig.stop:.2f} TP {sig.take_profit:.2f}")
        log_event(self.S, self.uid, "info", "open", msg)
        self.alerter.send(msg)
        return pos

    def _place_stop(self, pid, symbol, opp, size, price, cid):
        last = None
        for _ in range(3):
            try:
                r = self.client.place_order(pid, size, opp, "market_order", stop_price=price,
                                            stop_order_type="stop_loss_order", reduce_only=True,
                                            client_order_id=cid)
                oid = str(r.get("id"))
                self._order_row(cid, symbol, opp, size, float(price), "stop", status="open", ex_id=oid)
                return oid
            except AmbiguousOrderError as e:
                last = e
                found = self._find_order(pid, cid)
                if found:
                    return found
            except DeltaAPIError as e:
                last = e
                self.sleep(1)
        raise ExecutionHalt(str(last))

    # ---------- exits / reconciliation ----------
    def _flatten_product(self, pid, symbol, reason):
        pos = self._exchange_positions().get(pid)
        size = self._size(pos)
        if size != 0:
            side = "sell" if size > 0 else "buy"
            cid = self._cid(int(time.time()), pid, "x")
            try:
                self.client.place_order(pid, int(abs(size)), side, "market_order", reduce_only=True,
                                        client_order_id=cid)
                self._order_row(cid, symbol, side, abs(size), None, "close")
            except Exception as e:
                self.alerter.send(f"CRITICAL: could not close {symbol} position: {e}. CLOSE IT MANUALLY.")
                log_event(self.S, self.uid, "critical", "close_failed", f"{symbol}: {e}")
        self._cancel_all(pid)
        log_event(self.S, self.uid, "warn", "flatten", f"{symbol} flattened: {reason}")

    def flatten_all(self, prices, reason="kill"):
        for sym, pr in self.products.items():
            self._flatten_product(pr["id"], sym, reason)
        self._kill_reason = reason

    def _exit_from_fills(self, pos, order_id=None, order_ids=None):
        opp = "sell" if pos.side == "LONG" else "buy"
        try:
            fills = [f for f in (self.client.fills(pos.product_id) or []) if f.get("side") == opp]
        except Exception:
            return None, 0.0
        requested_ids = {str(x) for x in (order_ids or [])}
        if order_id:
            requested_ids.add(str(order_id))
        if requested_ids:
            matched = [f for f in fills if str(f.get("order_id")) in requested_ids]
            if not matched:
                return None, 0.0
            fills = matched
        fills.sort(key=lambda f: str(f.get("created_at", "")), reverse=True)
        need, qty, notional, comm = pos.contracts, 0.0, 0.0, 0.0
        for f in fills:
            take = min(float(f["size"]), need - qty)
            qty += take
            notional += take * float(f["price"])
            comm += abs(float(f.get("commission") or 0))
            if qty >= need:
                break
        if qty < need or qty == 0:
            return None, 0.0
        return notional / qty, comm

    def _finalize(self, pos, prices, order_id=None, order_ids=None, reason=None):
        self._cancel_position_protection(pos)
        s = sgn(pos.side)
        px, comm = self._exit_from_fills(pos, order_id, order_ids)
        estimated = px is None
        if estimated:
            px = prices.get(pos.symbol, pos.entry)
            comm = px * pos.units * self.taker_fee
        gross = s * (px - pos.entry) * pos.units
        fees = pos.entry_fee + comm
        net = gross - fees
        reason = reason or getattr(self, "_kill_reason", None) or (
            "tp" if abs(px - pos.tp) <= abs(px - pos.stop) else "stop")
        pos.status = "closed"
        with self.S() as db:
            db.merge(pos)
            db.add(Trade(user_id=self.uid, account_id=self.acct, mode="live", symbol=pos.symbol, side=pos.side, units=pos.units,
                         entry=pos.entry, exit=px, entry_ts=pos.entry_ts, exit_ts=int(time.time()),
                         gross=gross, fees=fees, funding=0.0, pnl=net,
                         r=net / pos.risk_amt if pos.risk_amt else 0.0, reason=reason,
                         estimated=estimated))
            db.commit()
        msg = (f"[LIVE] CLOSE {pos.side} {pos.symbol} @ {px:.2f} ({reason}) PnL ${net:.2f}"
               f"{' (estimated, funding not included)' if estimated else ''}")
        log_event(self.S, self.uid, "info", "close", msg)
        self.alerter.send(msg)

    def manage(self, candles, prices):
        ex = self._exchange_positions()
        db_pos = {p.product_id: p for p in open_positions(self.S, self.sc)}
        for pid, pos in db_pos.items():
            size = abs(self._size(ex.get(pid)))
            if size == 0:
                self._finalize(pos, prices)
                self._kill_reason = None
            else:
                if size != pos.contracts:
                    log_event(self.S, self.uid, "warn", "size_mismatch",
                              f"{pos.symbol}: db {pos.contracts} vs exchange {size:g}")
                    pos.contracts = int(size)
                    pos.units = size * self.by_id[pid]["contract_value"]
                self._maybe_trail(pos, candles.get(pos.symbol))
        untracked = [sym for sym, pr in self.products.items()
                     if pr["id"] not in db_pos and abs(self._size(ex.get(pr["id"]))) > 0]
        if untracked:
            raise ExecutionHalt(f"untracked exchange position on {', '.join(untracked)}")

    def _maybe_trail(self, pos, df):
        if not self.risk.trailing or df is None or df.empty:
            return
        bars = df[df.ts > pos.checked_ts]
        if bars.empty:
            return
        atr = ind.atr(df).iloc[-1]
        new = trail_stop(pos.side, pos.entry, pos.stop, pos.initial_stop, bars.high.max(),
                         bars.low.min(), atr, self.risk)
        pos.checked_ts = int(bars.ts.iloc[-1])
        if new and abs(new - pos.stop) >= 0.1 * abs(pos.entry - pos.initial_stop):
            self._move_stop(pos, new)
        with self.S() as db:
            db.merge(pos)
            db.commit()

    def _move_stop(self, pos, new):
        opp = "sell" if pos.side == "LONG" else "buy"
        tick = self.by_id[pos.product_id]["tick_size"]
        cid = self._cid(pos.signal_ts, pos.product_id, f"s{int(time.time()) % 100000}")
        try:
            r = self.client.place_order(pos.product_id, pos.contracts, opp, "market_order",
                                        stop_price=fmt_price(new, tick), stop_order_type="stop_loss_order",
                                        reduce_only=True, client_order_id=cid)
        except DeltaAPIError as e:
            log.warning("trail failed, old stop stays: %s", e)
            return
        old, pos.stop_order_id, pos.stop = pos.stop_order_id, str(r.get("id")), new
        if old:
            try:
                self.client.cancel_order(pos.product_id, old)
            except DeltaAPIError as e:
                log.warning("old stop cancel failed: %s", e)
        log_event(self.S, self.uid, "info", "trail", f"{pos.symbol} stop moved to {new:.2f}")

    # ---------- manual order cancel (called by the bot thread via the command mailbox) ----------
    def cancel_order(self, order_row_id):
        active = ("sent", "open", "pending", "partial", "unknown")
        with self.S() as db:
            row = db.scalar(select(Order).where(Order.id == order_row_id, Order.user_id == self.uid,
                                                Order.mode == "live"))
            if row is None:
                raise ValueError("order not found")
            db.expunge(row)
        if row.status not in active:
            return {"id": row.id, "status": row.status, "confirmed": row.status == "cancelled"}
        pid = (self.products.get(row.symbol) or {}).get("id")
        if not pid:
            raise DeltaAPIError("Cannot identify the product for this order; refresh status.")
        exchange_id = row.exchange_order_id
        if not exchange_id:
            match = next((o for o in (self.client.get_orders(pid) or [])
                          if o.get("client_order_id") == row.client_order_id), None)
            exchange_id = match.get("id") if match else None
        if not exchange_id:
            raise DeltaAPIError("Exchange order is no longer open or cannot be identified; refresh status.")
        self.client.cancel_order(pid, exchange_id)
        remaining = self.client.get_orders(pid) or []
        still_open = any(str(o.get("id")) == str(exchange_id) and
                         str(o.get("state") or o.get("status") or "open").lower()
                         in ("open", "pending", "partially_filled", "partial") for o in remaining)
        if still_open:
            raise DeltaAPIError("Exchange has not confirmed order cancellation; order remains unresolved.")
        self._set_order_state(row.client_order_id, "cancelled")
        return {"id": row.id, "status": "cancelled", "confirmed": True}
