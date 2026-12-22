import threading
import time

from cryptoquant.db import Order, Position
from cryptoquant.trader.live import LiveBroker, _b36
from cryptoquant.trader.risk import RiskConfig
from cryptoquant.trader.store import Scope, ukv_get
from tests.conftest import DummyAlerter, signup
from tests.test_supervisor import PRODUCTS, paper_pos, sup, wait
from tests.test_tenancy import uid_of


def test_api_close_goes_through_the_users_bot_and_returns_its_result(client, S, vault):
    h = signup(client)
    uid = uid_of(client, h)
    pid = paper_pos(S, uid)
    sv = sup(S, vault)
    t = threading.Thread(target=sv.run_forever, daemon=True)
    t.start()
    try:
        assert wait(lambda: ukv_get(S, uid, "engine_status") == "running")
        assert client.get("/api/status", headers=h).json()["engine_status"] == "running"
        r = client.post(f"/api/positions/{pid}/close", headers=h, json=dict(confirm=True))
        assert r.status_code == 200 and r.json()["status"] == "closed" and r.json()["mode"] == "paper"
        assert client.get("/api/positions", headers=h).json() == []
        assert len(client.get("/api/trades", headers=h).json()) == 1
        paper_pos(S, uid)
        paper_pos(S, uid, "ETHUSD")
        r = client.post("/api/positions/close-all", headers=h, json=dict(confirmation="CLOSE ALL"))
        assert r.json()["closed"] == 2 and r.json()["status"] == "closed"
        assert client.post("/api/positions/close-all", headers=h, json=dict(confirmation="nope")).status_code == 400
    finally:
        sv.stop(); t.join(timeout=25)


def test_close_is_refused_cleanly_when_the_bot_is_not_running(client, S):
    h = signup(client)
    pid = paper_pos(S, uid_of(client, h))
    assert client.post(f"/api/positions/{pid}/close", headers=h, json=dict(confirm=True)).status_code == 409


class _C:
    def get_orders(self, pid=None): return []
    def positions(self): return []


def test_manual_close_order_lookup_does_not_confuse_position_1_with_10_to_19(S):
    b = LiveBroker(_C(), S, Scope(1, "live", 7), {"BTCUSD": PRODUCTS["BTCUSD"]}, RiskConfig(), DummyAlerter())
    with S() as db:
        for cid in ("cqmanual1", "cqmanual1-2", "cqmanual10", "cqmanual12-3", "cqmanual100"):
            db.add(Order(user_id=1, account_id=7, client_order_id=cid, status="open", kind="close", mode="live"))
        db.add(Order(user_id=2, account_id=9, client_order_id="cqmanual1-9", status="open", kind="close", mode="live"))
        db.commit()
        assert [o.client_order_id for o in b._manual_close_orders(db, 1)] == ["cqmanual1", "cqmanual1-2"]
        assert [o.client_order_id for o in b._manual_close_orders(db, 12)] == ["cqmanual12-3"]


def test_client_order_ids_are_unique_per_user_and_short_enough(S):
    mk = lambda uid: LiveBroker(_C(), S, Scope(uid, "live", 1), {"BTCUSD": PRODUCTS["BTCUSD"]}, RiskConfig(), DummyAlerter())
    a, b = mk(1), mk(98765)
    assert a._cid(1700000000, 27, "e") != b._cid(1700000000, 27, "e")
    assert len(b._cid(1700000000, 123456, "s99999")) <= 32 and _b36(35) == "z" and _b36(36) == "10"
