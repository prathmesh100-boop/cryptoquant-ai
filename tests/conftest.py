import pytest

from cryptoquant import accounts as acc
from cryptoquant.config import Settings
from cryptoquant.db import make_session
from cryptoquant.security import Vault, generate_master_key


@pytest.fixture
def S(tmp_path):
    return make_session(f"sqlite:///{tmp_path}/t.db")


class DummyAlerter:
    def __init__(self):
        self.sent = []
        self.chat_id = ""

    def send(self, text):
        self.sent.append(text)


class FakeExchange:
    """Stands in for DeltaClient in API/mode tests. Records the key it was built with."""
    instances = []
    reject = False
    positions_open = []
    orders_open = []

    def __init__(self, base_url, key="", secret="", **kw):
        self.base_url, self.key, self.secret = base_url, key, secret
        FakeExchange.instances.append(self)

    def _auth(self):
        if FakeExchange.reject:
            from cryptoquant.exchange.delta_client import DeltaAPIError
            raise DeltaAPIError("401: invalid_api_key")

    def products(self):
        return [dict(id=27, symbol=s, contract_value="1", tick_size="0.5", settling_asset={"symbol": "USD"},
                     contract_type="perpetual_futures") for s in ("BTCUSD", "ETHUSD", "SOLUSD")]

    def wallet_balances(self):
        self._auth()
        return [dict(asset_symbol="USD", balance="1000", available_balance="900")]

    def positions(self):
        self._auth()
        return list(FakeExchange.positions_open)

    def open_orders(self):
        self._auth()
        return list(FakeExchange.orders_open)


@pytest.fixture(autouse=True)
def reset_fake():
    FakeExchange.instances, FakeExchange.reject = [], False
    FakeExchange.positions_open, FakeExchange.orders_open = [], []


@pytest.fixture
def settings(tmp_path):
    return Settings(jwt_secret="j" * 40, master_key=generate_master_key(), allow_real_money=True,
                    strategy={}, risk={"risk_per_trade": 0.01, "leverage": 3},
                    promotion={"min_trades": 2, "min_days": 0, "min_profit_factor": 0, "require_positive_pnl": False})


@pytest.fixture
def vault(settings):
    return Vault(settings.master_key)


@pytest.fixture
def client(S, settings, vault):
    from starlette.testclient import TestClient
    from cryptoquant.api import create_app
    return TestClient(create_app(S, settings, vault, client_factory=FakeExchange))


PW = "Str0ng-Passw0rd!"


def signup(client, email="a@example.com", pw=PW):
    r = client.post("/api/auth/register", json=dict(email=email, password=pw, accept_terms=True))
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def add_account(client, h, label="k1", env="testnet", pw=PW):
    r = client.post("/api/exchange/accounts", headers=h, json=dict(
        label=label, region="india", env=env, api_key="KEY-ABCDEFGH-1234", api_secret="SECRET-VERY-LONG-9999",
        no_withdraw_attested=True, password=pw))
    assert r.status_code == 200, r.text
    return r.json()["account"]
