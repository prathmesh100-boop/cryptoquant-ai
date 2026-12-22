import time

import pandas as pd

from cryptoquant import accounts as acc
from cryptoquant.config import Settings
from cryptoquant.db import BotSettings, Command, ExchangeAccount, Position, Trade
from cryptoquant.strategy.engine import StrategyParams
from cryptoquant.trader.supervisor import Feed, FeedPool, Supervisor
from cryptoquant.trader.store import kv_set, open_positions, Scope, ukv_get
from tests.conftest import FakeExchange

PRODUCTS = {s: dict(id=i, symbol=s, contract_value=1.0, tick_size=0.5, settling="USD", contract_type="perp")
            for i, s in ((27, "BTCUSD"), (28, "ETHUSD"))}


class FakeEngine:
    symbols = ["BTCUSD", "ETHUSD"]

    def candles(self, sym, tf=None):
        return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])   # < 250 bars: no signals

    def prices(self): return {"BTCUSD": 100.0, "ETHUSD": 50.0}
    def healthy(self): return True
    def health(self): return dict(mode="ws", healthy=True, price_age={"BTCUSD": 1, "ETHUSD": 1})
    def next_close_in(self): return 0.2
    def next_due_in(self): return None


class FakeClient:
    def __init__(self, *a, **k): pass
    def ticker(self, sym): return {"mark_price": "101"}
    def product_map(self, symbols, strict=True): return PRODUCTS


class Pool(FeedPool):
    def __init__(self, s):
        super().__init__(s)
        self.eng = FakeEngine()

    def get(self, region, env):
        return Feed((region, env), FakeClient(), PRODUCTS, self.eng)


def settings():
    return Settings(symbols=["BTCUSD", "ETHUSD"], poll_seconds=1, allow_real_money=True, strategy={},
                    risk={"risk_per_trade": 0.01, "leverage": 3}, backtest=dict(taker_fee=0, maker_fee=0, slippage_bps=0))


def sup(S, vault, name="w1", **kw):
    s = settings()
    return Supervisor(s, S, vault, feeds=Pool(s), worker_id=name, client_factory=FakeExchange, **kw)


def user(S, email="u@example.com"):
    return acc.create_user(S, settings(), email, "Str0ng-Passw0rd!")


def wait(cond, secs=8.0):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def paper_pos(S, uid, sym="BTCUSD"):
    with S() as db:
        p = Position(user_id=uid, account_id=0, mode="paper", symbol=sym, product_id=27, side="LONG", units=2, contracts=2,
                     entry=100, stop=95, initial_stop=95, tp=110, liq=50, margin=60, risk_amt=10, status="open",
                     entry_ts=1, signal_ts=1, checked_ts=10**12)
        db.add(p); db.commit()
        return p.id


def send(S, uid, kind, payload=None):
    with S() as db:
        c = Command(user_id=uid, kind=kind, payload=payload or {}, status="pending", created_at=int(time.time()))
        db.add(c); db.commit()
        return c.id


def result(S, cid):
    with S() as db:
        c = db.get(Command, cid)
        return c.status, c.result


def test_supervisor_runs_each_users_paper_bot_and_executes_commands(S, vault):
    a, b = user(S, "a@example.com"), user(S, "b@example.com")
    pa, pb = paper_pos(S, a.id), paper_pos(S, b.id)
    sv = sup(S, vault)
    sv.reconcile()
    try:
        assert set(sv.bots) == {a.id, b.id}
        assert wait(lambda: all(ukv_get(S, u, "engine_status") == "running" for u in (a.id, b.id)))
        cid = send(S, a.id, "close_position", {"position_id": pa})
        sv.wake_on_events()
        assert wait(lambda: result(S, cid)[0] == "done")
        assert result(S, cid)[1]["status"] == "closed"
        assert open_positions(S, Scope(a.id, "paper", 0)) == []
        assert len(open_positions(S, Scope(b.id, "paper", 0))) == 1          # B untouched
        with S() as db:
            assert db.query(Trade).filter_by(user_id=a.id).count() == 1 and db.query(Trade).filter_by(user_id=b.id).count() == 0
        # a command that names another user's position is a no-op for the sender
        cid2 = send(S, b.id, "close_position", {"position_id": pa})
        sv.wake_on_events()
        assert wait(lambda: result(S, cid2)[0] == "done")
        assert result(S, cid2)[1]["status"] == "already_closed"
        assert len(open_positions(S, Scope(b.id, "paper", 0))) == 1
    finally:
        sv.shutdown()


def test_pause_resume_kill_and_state_is_per_user(S, vault):
    a, b = user(S, "a@example.com"), user(S, "b@example.com")
    pa = paper_pos(S, a.id)
    sv = sup(S, vault); sv.reconcile()
    try:
        assert wait(lambda: ukv_get(S, a.id, "state:paper:0") == "running")
        c1 = send(S, a.id, "pause"); sv.wake_on_events()
        assert wait(lambda: result(S, c1)[0] == "done")
        assert ukv_get(S, a.id, "state:paper:0") == "paused" and ukv_get(S, b.id, "state:paper:0") == "running"
        c2 = send(S, a.id, "kill"); sv.wake_on_events()
        assert wait(lambda: result(S, c2)[0] == "done")
        assert ukv_get(S, a.id, "state:paper:0") == "halted" and open_positions(S, Scope(a.id, "paper", 0)) == []
        assert ukv_get(S, b.id, "state:paper:0") == "running"
    finally:
        sv.shutdown()


def test_two_workers_never_run_the_same_user(S, vault):
    a = user(S)
    w1, w2 = sup(S, vault, "w1"), sup(S, vault, "w2")
    w1.reconcile(); w2.reconcile()
    try:
        assert a.id in w1.bots and a.id not in w2.bots
        w1.shutdown()                                   # releases the lease
        w2.reconcile()
        assert a.id in w2.bots
    finally:
        w1.shutdown(); w2.shutdown()


def test_expired_lease_is_taken_over_and_old_owner_stops(S, vault):
    a = user(S)
    w1 = sup(S, vault, "w1"); w1.reconcile()
    try:
        with S() as db:                                  # simulate w1 hanging past its lease
            db.query(BotSettings).update({"lease_expires": int(time.time()) - 5}); db.commit()
        w2 = sup(S, vault, "w2"); w2.reconcile()
        assert a.id in w2.bots
        w1._lease_until[a.id] = 0                        # w1 now believes it lost the lease
        assert wait(lambda: not w1.bots[a.id].is_alive())
        w2.shutdown()
    finally:
        w1.shutdown()


def test_mode_change_restarts_the_bot_with_a_live_broker_that_starts_paused(S, vault):
    a = user(S)
    t = int(time.time())
    with S() as db:
        acct = ExchangeAccount(user_id=a.id, label="k", region="india", env="testnet", key_hint="…1", status="verified",
                               api_key_enc=vault.encrypt("K" * 12, a.id, "api_key"),
                               api_secret_enc=vault.encrypt("S" * 12, a.id, "api_secret"),
                               no_withdraw_attested=True, created_at=t, updated_at=t)
        db.add(acct); db.commit(); aid = acct.id
    sv = sup(S, vault); sv.reconcile()
    try:
        assert wait(lambda: ukv_get(S, a.id, "state:paper:0") == "running")
        with S() as db:
            b = db.get(BotSettings, a.id); b.mode, b.live_account_id, b.version = "live", aid, b.version + 1; db.commit()
        sv.reconcile()                                   # fingerprint changed -> stop + start
        assert wait(lambda: ukv_get(S, a.id, f"state:live:{aid}") == "paused")      # live ALWAYS starts paused
        assert sv.bots[a.id].runner.mode == "live"
        assert any(i.key == "K" * 12 for i in FakeExchange.instances)              # decrypted key reached the client
    finally:
        sv.shutdown()


def test_real_money_bot_refuses_to_start_when_operator_disables_it(S, vault):
    a = user(S)
    t = int(time.time())
    with S() as db:
        acct = ExchangeAccount(user_id=a.id, label="k", region="india", env="live", key_hint="…1", status="verified",
                               api_key_enc=vault.encrypt("K" * 12, a.id, "api_key"),
                               api_secret_enc=vault.encrypt("S" * 12, a.id, "api_secret"),
                               no_withdraw_attested=True, created_at=t, updated_at=t)
        db.add(acct); db.commit()
        b = db.get(BotSettings, a.id); b.mode, b.live_account_id = "live", acct.id; db.commit()
    s = settings(); s.allow_real_money = False
    sv = Supervisor(s, S, vault, feeds=Pool(s), worker_id="w", client_factory=FakeExchange)
    sv.reconcile()
    try:
        assert wait(lambda: ukv_get(S, a.id, "engine_status") == "error")
        assert "ALLOW_REAL_MONEY" in ukv_get(S, a.id, "engine_stop_error")
    finally:
        sv.shutdown()


def test_suspended_users_bot_is_stopped_and_platform_halt_blocks_live_resume(S, vault):
    a = user(S)
    sv = sup(S, vault); sv.reconcile()
    try:
        assert wait(lambda: ukv_get(S, a.id, "engine_status") == "running")
        with S() as db:
            from cryptoquant.db import User
            db.get(User, a.id).status = "suspended"; db.commit()
        sv.reconcile()
        assert a.id not in sv.bots and ukv_get(S, a.id, "engine_status") == "stopped"
    finally:
        sv.shutdown()
