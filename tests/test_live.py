import pytest

from cryptoquant.exchange.delta_client import AmbiguousOrderError, DeltaAPIError
from cryptoquant.strategy.engine import Signal
from cryptoquant.trader.live import ExecutionHalt, LiveBroker
from cryptoquant.trader.risk import RiskConfig, size_position
from cryptoquant.trader.store import Scope, open_positions, recent
from cryptoquant.db import Trade
from tests.conftest import DummyAlerter

SC = Scope(1, "live", 7)
PRODUCT = dict(id=27, symbol="BTCUSD", contract_value=1.0, tick_size=0.5, settling="USD")


class FakeClient:
    def __init__(self):
        self.calls, self.pos, self.orders, self.fill_list = [], {}, [], []
        self.fail_stop, self.ambiguous_entry = False, False

    def set_leverage(self, pid, lev): self.calls.append(("lev", pid, lev))

    def place_order(self, product_id, size, side, order_type="market_order", limit_price=None,
                    stop_price=None, stop_order_type=None, reduce_only=False,
                    client_order_id=None, time_in_force=None):
        self.calls.append(dict(size=size, side=side, type=order_type, limit=limit_price, stop=stop_price,
                               stop_type=stop_order_type, ro=reduce_only, cid=client_order_id))
        oid = 100 + len(self.calls)
        if stop_order_type:
            if self.fail_stop:
                raise DeltaAPIError("stop rejected")
        elif order_type == "market_order":
            if reduce_only:
                self.pos.pop(product_id, None)
            else:
                self.pos[product_id] = dict(product_id=product_id, size=size if side == "buy" else -size,
                                            entry_price="100")
                if self.ambiguous_entry:
                    raise AmbiguousOrderError("timeout")
            return {"id": oid}
        self.orders.append(dict(id=oid, client_order_id=client_order_id))
        return {"id": oid, "state": "open"}

    def positions(self): return list(self.pos.values())
    def get_orders(self, product_id=None): return list(self.orders)
    def cancel_order(self, pid, oid): self.orders = [o for o in self.orders if str(o["id"]) != str(oid)]
    def fills(self, pid, page_size=50): return self.fill_list
    def wallet_balances(self): return [{"asset_symbol": "USD", "balance": "10000"}]


def make(S, client=None, **kw):
    c = client or FakeClient()
    return c, LiveBroker(c, S, SC, {"BTCUSD": PRODUCT}, RiskConfig(leverage=3), DummyAlerter(),
                         sleep=lambda *_: None, **kw)


SIG = Signal(ts=1000, side="LONG", entry=100, stop=95, take_profit=110, reasons=[])
DEC = size_position(10_000, 0.01, 100, 95, 110, 1, 3, 0.005, 1.0)


def test_open_places_entry_stop_and_tp(S):
    c, b = make(S)
    pos = b.open("BTCUSD", SIG, DEC, PRODUCT, 2000)
    assert pos and pos.contracts == 20 and len(open_positions(S, SC)) == 1
    entry, stop, tp = [x for x in c.calls if isinstance(x, dict)]
    assert entry["type"] == "market_order" and not entry["ro"] and entry["side"] == "buy"
    assert stop["stop_type"] == "stop_loss_order" and stop["ro"] and stop["side"] == "sell" and stop["stop"] == "95.0"
    assert tp["type"] == "limit_order" and tp["ro"] and tp["limit"] == "110.0"
    assert entry["cid"] == "cq1x100027e"                     # deterministic id


def test_stop_failure_flattens_and_halts(S):
    c, b = make(S)
    c.fail_stop = True
    with pytest.raises(ExecutionHalt):
        b.open("BTCUSD", SIG, DEC, PRODUCT, 2000)
    assert c.pos == {} and open_positions(S, SC) == []


def test_ambiguous_entry_is_confirmed_via_position(S):
    c, b = make(S)
    c.ambiguous_entry = True
    assert b.open("BTCUSD", SIG, DEC, PRODUCT, 2000) is not None


def test_reconcile_records_exchange_closed_trade(S):
    c, b = make(S)
    b.open("BTCUSD", SIG, DEC, PRODUCT, 2000)
    c.pos = {}                                              # exchange closed it (TP hit)
    c.fill_list = [dict(side="sell", size=20, price="110", commission="0.5", created_at="2026-01-01")]
    b.manage({}, {})
    t = recent(S, Trade, SC)[0]
    assert t["reason"] == "tp" and t["exit"] == 110 and not t["estimated"]
    assert abs(t["pnl"] - (200 - 1.0 - 0.5)) < 1e-6
    assert open_positions(S, SC) == [] and c.orders == []   # leftover orders cancelled


def test_untracked_position_halts(S):
    c, b = make(S)
    c.pos = {27: dict(product_id=27, size=5, entry_price="100")}
    assert b.sync() and "BTCUSD" in b.sync()[0]
    with pytest.raises(ExecutionHalt):
        b.manage({}, {})


def test_flatten_all_closes_and_cancels(S):
    c, b = make(S)
    b.open("BTCUSD", SIG, DEC, PRODUCT, 2000)
    b.flatten_all({"BTCUSD": 100}, "kill")
    assert c.pos == {} and c.orders == []
    b.manage({}, {"BTCUSD": 100})
    assert recent(S, Trade, SC)[0]["reason"] == "kill"


def test_manual_live_close_is_reduce_only_and_finalizes_only_after_exchange_flat(S):
    c, b = make(S)
    pos = b.open("BTCUSD", SIG, DEC, PRODUCT, 2000)
    result = b.close_position(pos, mark_price=105)
    close_call = [x for x in c.calls if isinstance(x, dict) and x["cid"].startswith("cqmanual")][0]
    assert close_call["ro"] is True and close_call["side"] == "sell"
    assert result["status"] == "closed" and open_positions(S, SC) == []
    trade = recent(S, Trade, SC)[0]
    assert trade["reason"] == "manual" and trade["estimated"] is True


class PartialCloseClient(FakeClient):
    def place_order(self, product_id, size, side, order_type="market_order", limit_price=None,
                    stop_price=None, stop_order_type=None, reduce_only=False,
                    client_order_id=None, time_in_force=None):
        if reduce_only and order_type == "market_order" and stop_order_type is None:
            self.calls.append(dict(size=size, side=side, type=order_type, ro=True, cid=client_order_id))
            oid = 900 + len(self.calls)
            current = self.pos[product_id]
            current["size"] = int(current["size"] / 2)
            self.orders.append(dict(id=oid, client_order_id=client_order_id, state="open"))
            return {"id": oid, "state": "open"}
        return super().place_order(product_id, size, side, order_type, limit_price, stop_price,
                                   stop_order_type, reduce_only, client_order_id, time_in_force)


def test_partial_close_keeps_position_open_and_prevents_duplicate_submission(S):
    c, b = make(S, PartialCloseClient())
    pos = b.open("BTCUSD", SIG, DEC, PRODUCT, 2000)
    first = b.close_position(pos, mark_price=105)
    calls_after_first = len([x for x in c.calls if isinstance(x, dict) and x.get("cid", "").startswith("cqmanual")])
    second = b.close_position(pos, mark_price=105)
    assert first["status"] == second["status"] == "partial"
    assert first["remaining_contracts"] == 10
    assert calls_after_first == 1
    assert len([x for x in c.calls if isinstance(x, dict) and x.get("cid", "").startswith("cqmanual")]) == 1
    assert open_positions(S, SC)[0].contracts == 10


class TerminalPartialCloseClient(PartialCloseClient):
    def place_order(self, *args, **kwargs):
        result = super().place_order(*args, **kwargs)
        if kwargs.get("reduce_only"):
            # The exchange no longer lists a terminal partial order as open.
            self.orders.clear()
        return result


def test_terminal_partial_close_can_retry_only_exchange_remaining_size(S):
    c, b = make(S, TerminalPartialCloseClient())
    pos = b.open("BTCUSD", SIG, DEC, PRODUCT, 2000)
    first = b.close_position(pos, mark_price=105)
    second = b.close_position(pos, mark_price=105)
    close_calls = [x for x in c.calls if isinstance(x, dict) and x.get("cid", "").startswith("cqmanual")]
    assert first["status"] == second["status"] == "partial"
    assert [call["size"] for call in close_calls] == [20, 10]
    assert close_calls[0]["cid"] != close_calls[1]["cid"]
    assert all(call["ro"] is True for call in close_calls)
    assert open_positions(S, SC)[0].contracts == 5


class RejectCloseClient(FakeClient):
    def place_order(self, product_id, size, side, order_type="market_order", limit_price=None,
                    stop_price=None, stop_order_type=None, reduce_only=False,
                    client_order_id=None, time_in_force=None):
        if reduce_only and order_type == "market_order" and stop_order_type is None:
            raise DeltaAPIError("close rejected by exchange")
        return super().place_order(product_id, size, side, order_type, limit_price, stop_price,
                                   stop_order_type, reduce_only, client_order_id, time_in_force)


def test_rejected_manual_close_keeps_position_open_and_records_failure(S):
    c, b = make(S, RejectCloseClient())
    pos = b.open("BTCUSD", SIG, DEC, PRODUCT, 2000)
    with pytest.raises(DeltaAPIError, match="close rejected"):
        b.close_position(pos, mark_price=105)
    assert len(open_positions(S, SC)) == 1
    close_order = recent(S, __import__("cryptoquant.db", fromlist=["Order"]).Order, SC)[0]
    assert close_order["kind"] == "close" and close_order["status"] == "rejected"


def test_capital_cap_limits_equity(S):
    _, b = make(S, capital_cap=2500)
    assert b.equity({}) == 2500
