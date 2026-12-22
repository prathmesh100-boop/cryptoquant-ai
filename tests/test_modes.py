"""The paper -> live switch: every guard is enforced by the server."""
import time

from cryptoquant.db import BotSettings, EquitySnap
from cryptoquant.trader.store import audit  # noqa: F401
from tests.conftest import FakeExchange, PW, add_account, signup
from tests.test_tenancy import seed_pos, seed_trade, uid_of

PHRASE = "ENABLE LIVE TRADING"


def go_live(client, h, acct, **kw):
    body = dict(mode="live", confirm=True, phrase=PHRASE, password=PW, ack_risk=True, account_id=acct["id"],
                live_capital_cap=500)
    body.update(kw)
    return client.post("/api/mode", headers=h, json=body)


def test_cannot_go_live_without_an_exchange_account(client):
    h = signup(client)
    v = client.get("/api/mode/validation?target=live", headers=h).json()
    assert not v["ready"] and any("Connect an exchange account" in f for f in v["failures"])
    r = client.post("/api/mode", headers=h, json=dict(mode="live", confirm=True, phrase=PHRASE, password=PW))
    assert r.status_code == 409


def test_testnet_goes_live_without_track_record_and_starts_paused_flag(client, S):
    h = signup(client)
    acct = add_account(client, h, env="testnet")
    r = go_live(client, h, acct, ack_risk=False)
    assert r.status_code == 200 and r.json()["mode"] == "live" and r.json()["starts_paused"]
    with S() as db:
        b = db.get(BotSettings, uid_of(client, h))
        assert b.mode == "live" and b.live_account_id == acct["id"] and b.version == 2 and b.promoted_at
    st = client.get("/api/status", headers=h).json()
    assert st["label"] == "TESTNET" and st["account"]["id"] == acct["id"]


def test_typed_phrase_password_and_risk_ack_are_all_required(client):
    h = signup(client)
    acct = add_account(client, h, env="live")
    for uid_kw in (dict(phrase="enable live trading"), dict(phrase="")):
        assert go_live(client, h, acct, **uid_kw).status_code == 400
    assert go_live(client, h, acct, password="wrong").status_code == 403
    assert go_live(client, h, acct, ack_risk=False).status_code == 400
    assert go_live(client, h, acct, confirm=False).status_code == 400


def test_real_money_needs_paper_track_record_cap_and_operator_switch(client, S, settings):
    h = signup(client)
    uid = uid_of(client, h)
    acct = add_account(client, h, env="live")
    r = go_live(client, h, acct)
    assert r.status_code == 409 and any("paper trades" in f.lower() for f in r.json()["detail"]["failures"])
    for _ in range(2):
        seed_trade(S, uid, 10.0)
    assert go_live(client, h, acct, live_capital_cap=0).status_code == 409           # real money needs a cap
    settings.allow_real_money = False
    r = go_live(client, h, acct)
    assert r.status_code == 409 and any("not enabled" in f for f in r.json()["detail"]["failures"])
    settings.allow_real_money = True
    r = go_live(client, h, acct)
    assert r.status_code == 200, r.text


def test_profit_factor_and_positive_pnl_gates_are_configurable(client, S, settings):
    settings.promotion.update(min_profit_factor=1.5, require_positive_pnl=True)
    h = signup(client)
    uid = uid_of(client, h)
    acct = add_account(client, h, env="live")
    seed_trade(S, uid, 10.0); seed_trade(S, uid, -20.0)
    f = go_live(client, h, acct).json()["detail"]["failures"]
    assert any("profit factor" in x.lower() for x in f) and any("P&L" in x for x in f)


def test_open_paper_positions_block_unless_closed_by_the_wizard(client, S):
    h = signup(client)
    uid = uid_of(client, h)
    acct = add_account(client, h, env="testnet")
    seed_pos(S, uid)
    r = go_live(client, h, acct)
    assert r.status_code == 409 and any("paper position" in f for f in r.json()["detail"]["failures"])


def test_exchange_must_be_flat_and_symbols_listed(client):
    h = signup(client)
    acct = add_account(client, h, env="testnet")
    FakeExchange.positions_open = [dict(product_id=27, size="3")]
    r = go_live(client, h, acct)
    assert r.status_code == 409 and any("open position" in f for f in r.json()["detail"]["failures"])
    FakeExchange.positions_open = []
    FakeExchange.orders_open = [dict(product_id=27, id=1)]
    assert go_live(client, h, acct).status_code == 409
    FakeExchange.orders_open = []
    FakeExchange.reject = True
    assert go_live(client, h, acct).status_code == 409                               # exchange rejects the key
    FakeExchange.reject = False
    assert go_live(client, h, acct).status_code == 200


def test_cannot_use_another_users_account_to_go_live(client):
    a, b = signup(client, "a@example.com"), signup(client, "b@example.com")
    acct = add_account(client, a)
    r = go_live(client, b, acct)
    assert r.status_code == 409 and "Connect an exchange account" in str(r.json())


def test_switch_back_to_paper_needs_flat_live_book_and_is_audited(client, S):
    h = signup(client)
    uid = uid_of(client, h)
    acct = add_account(client, h, env="testnet")
    assert go_live(client, h, acct).status_code == 200
    with S() as db:
        from cryptoquant.db import Position
        db.add(Position(user_id=uid, account_id=acct["id"], mode="live", symbol="BTCUSD", product_id=27, side="LONG",
                        units=1, contracts=1, entry=1, stop=1, initial_stop=1, tp=2, liq=0, margin=1, risk_amt=1,
                        status="open", entry_ts=1, signal_ts=1, checked_ts=1)); db.commit()
    back = dict(mode="paper", confirm=True)
    assert client.post("/api/mode", headers=h, json=back).status_code == 409
    with S() as db:
        db.query(__import__("cryptoquant.db", fromlist=["Position"]).Position).update({"status": "closed"}); db.commit()
    assert client.post("/api/mode", headers=h, json=back).json()["mode"] == "paper"
    hist = client.get("/api/mode/history", headers=h).json()
    assert [x["action"] for x in hist] == ["mode.paper", "mode.live"]
    assert hist[1]["detail"]["account"]["env"] == "testnet" and "trades" in hist[1]["detail"]["paper"]


def test_paper_history_is_separate_from_live_history(client, S):
    h = signup(client)
    uid = uid_of(client, h)
    acct = add_account(client, h, env="testnet")
    seed_trade(S, uid, 50.0)
    assert go_live(client, h, acct).status_code == 200
    assert client.get("/api/trades", headers=h).json() == []                         # live book starts empty
    seed_trade(S, uid, 7.0, mode="live", acct=acct["id"])
    assert [t["pnl"] for t in client.get("/api/trades", headers=h).json()] == [7.0]
    client.post("/api/mode", headers=h, json=dict(mode="paper", confirm=True))
    assert [t["pnl"] for t in client.get("/api/trades", headers=h).json()] == [50.0]
