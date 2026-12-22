"""Customer A must never see or touch customer B's data or keys."""
from cryptoquant.db import ExchangeAccount, Position, Trade
from tests.conftest import FakeExchange, PW, add_account, signup


def seed_trade(S, uid, pnl, mode="paper", acct=0):
    with S() as db:
        db.add(Trade(user_id=uid, account_id=acct, mode=mode, symbol="BTCUSD", side="LONG", units=1, entry=1, exit=2,
                     entry_ts=1, exit_ts=2, gross=pnl, fees=0, funding=0, pnl=pnl, r=1, reason="tp"))
        db.commit()


def seed_pos(S, uid):
    with S() as db:
        p = Position(user_id=uid, account_id=0, mode="paper", symbol="BTCUSD", product_id=1, side="LONG", units=1,
                     contracts=1, entry=1, stop=1, initial_stop=1, tp=2, liq=0, margin=1, risk_amt=1, status="open",
                     entry_ts=1, signal_ts=1, checked_ts=1)
        db.add(p); db.commit()
        return p.id


def uid_of(client, h):
    return client.get("/api/auth/me", headers=h).json()["id"]


def test_trading_data_is_isolated(client, S):
    a, b = signup(client, "a@example.com"), signup(client, "b@example.com")
    ua, ub = uid_of(client, a), uid_of(client, b)
    seed_trade(S, ua, 111.0)
    seed_trade(S, ub, -5.0)
    pa, pb = seed_pos(S, ua), seed_pos(S, ub)
    assert [t["pnl"] for t in client.get("/api/trades", headers=a).json()] == [111.0]
    assert [t["pnl"] for t in client.get("/api/trades", headers=b).json()] == [-5.0]
    assert client.get("/api/stats", headers=a).json()["total_pnl"] == 111.0
    assert [p["id"] for p in client.get("/api/positions", headers=b).json()] == [pb]
    assert pa not in [p["id"] for p in client.get("/api/positions", headers=b).json()]


def test_cannot_close_someone_elses_position_or_read_their_command(client, S):
    a, b = signup(client, "a@example.com"), signup(client, "b@example.com")
    pa = seed_pos(S, uid_of(client, a))
    # B has no running bot in this test; the command is queued under B's id, so it can never address A's row
    from cryptoquant.trader.store import ukv_set
    import time
    ukv_set(S, uid_of(client, b), "heartbeat", int(time.time()))
    r = client.post(f"/api/positions/{pa}/close", headers=b, json=dict(confirm=True))
    assert r.status_code == 200 and r.json()["status"] == "queued"      # queued for B's bot only
    cid = r.json()["command_id"]
    assert client.get(f"/api/commands/{cid}", headers=a).status_code == 404
    assert client.get(f"/api/commands/{cid}", headers=b).status_code == 200


def test_exchange_secrets_are_encrypted_masked_and_never_returned(client, S, vault):
    a = signup(client, "a@example.com")
    acct = add_account(client, a)
    assert acct["key_hint"].endswith("1234") and acct["status"] == "verified"
    body = client.get("/api/exchange/accounts", headers=a).text
    assert "SECRET-VERY-LONG-9999" not in body and "KEY-ABCDEFGH-1234" not in body
    assert "SECRET-VERY-LONG-9999" not in client.get("/api/settings", headers=a).text
    with S() as db:
        row = db.get(ExchangeAccount, acct["id"])
        assert "SECRET" not in row.api_secret_enc and "KEY-ABCD" not in row.api_key_enc
        assert vault.decrypt(row.api_secret_enc, row.user_id, "api_secret") == "SECRET-VERY-LONG-9999"
    # the exchange saw the real credentials
    assert any(i.secret == "SECRET-VERY-LONG-9999" for i in FakeExchange.instances)


def test_other_user_cannot_see_verify_or_delete_my_account(client):
    a, b = signup(client, "a@example.com"), signup(client, "b@example.com")
    acct = add_account(client, a)
    assert client.get("/api/exchange/accounts", headers=b).json()["accounts"] == []
    assert client.post(f"/api/exchange/accounts/{acct['id']}/verify", headers=b).status_code == 404
    assert client.delete(f"/api/exchange/accounts/{acct['id']}", headers={**b, "X-Confirm-Password": PW}).status_code == 404
    assert client.get("/api/mode/validation?target=live&account_id=%d" % acct["id"], headers=b).json()["ready"] is False


def test_adding_a_key_needs_password_attestation_and_a_working_key(client):
    a = signup(client, "a@example.com")
    base = dict(label="k", region="india", env="testnet", api_key="KEY-ABCDEFGH-1234",
                api_secret="SECRET-VERY-LONG-9999", no_withdraw_attested=True, password=PW)
    assert client.post("/api/exchange/accounts", headers=a, json={**base, "password": "wrong"}).status_code == 403
    assert client.post("/api/exchange/accounts", headers=a, json={**base, "no_withdraw_attested": False}).status_code == 400
    FakeExchange.reject = True
    r = client.post("/api/exchange/accounts", headers=a, json=base)
    assert r.status_code == 400 and "SECRET-VERY-LONG-9999" not in r.text
    assert client.get("/api/exchange/accounts", headers=a).json()["accounts"] == []


def test_settings_are_bounded_and_symbol_removal_blocked_while_held(client, S):
    a = signup(client, "a@example.com")
    ok = client.put("/api/settings", headers=a, json=dict(risk=dict(risk_per_trade=0.005, leverage=2)))
    assert ok.status_code == 200 and ok.json()["risk"]["leverage"] == 2
    for bad in (dict(risk=dict(risk_per_trade=0.5)), dict(risk=dict(leverage=100)), dict(risk=dict(maint_margin=0)),
                dict(risk=dict(trailing=True)), dict(symbols=["DOGEUSD"]), dict(symbols=[]),
                dict(risk=dict(leverage="3; DROP")), dict(paper_equity=1)):
        assert client.put("/api/settings", headers=a, json=bad).status_code == 400, bad
    seed_pos(S, uid_of(client, a))
    r = client.put("/api/settings", headers=a, json=dict(symbols=["ETHUSD"]))
    assert r.status_code == 409
    assert client.put("/api/settings", headers=a, json=dict(paper_equity=500)).status_code == 409  # locked once trading
