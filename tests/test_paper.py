import pandas as pd

from cryptoquant.backtest.engine import BTConfig
from cryptoquant.strategy.engine import Signal
from cryptoquant.trader.paper import PaperBroker
from cryptoquant.trader.risk import RiskConfig, size_position
from cryptoquant.trader.store import Scope, open_positions, recent
from cryptoquant.db import Trade
from tests.conftest import DummyAlerter

PRODUCT = dict(id=27, symbol="BTCUSD", contract_value=1.0, tick_size=0.5, settling="USD")
SC = Scope(1, "paper", 0)
ZERO = BTConfig(taker_fee=0, maker_fee=0, slippage_bps=0, funding_per_8h=0)


def broker(S):
    return PaperBroker(S, SC, ZERO, RiskConfig(), 10_000, DummyAlerter(), 900)


def sig(side="LONG", stop=95, tp=110):
    return Signal(ts=1_000_000, side=side, entry=100, stop=stop, take_profit=tp, reasons=[])


def bars(*rows):
    return pd.DataFrame([dict(ts=1_000_000 + 900 * (i + 1), open=o, high=h, low=l, close=c, volume=1)
                         for i, (o, h, l, c) in enumerate(rows)])


def test_paper_take_profit_cycle(S):
    b = broker(S)
    dec = size_position(10_000, 0.01, 100, 95, 110, 1, 3, 0.005, 1.0)
    assert b.open("BTCUSD", sig(), dec, PRODUCT, 1_000_900) is not None
    assert len(open_positions(S, SC)) == 1
    b.manage({"BTCUSD": bars((100, 101, 99, 100), (100, 111, 99, 110))}, {})
    assert open_positions(S, SC) == []
    t = recent(S, Trade, SC)[0]
    assert t["reason"] == "tp" and abs(t["pnl"] - 200) < 1e-6 and abs(t["r"] - 2) < 1e-6
    assert abs(b.equity({}) - 10_200) < 1e-6


def test_paper_stop_wins_same_bar_and_short(S):
    b = broker(S)
    dec = size_position(10_000, 0.01, 100, 105, 90, -1, 3, 0.005, 1.0)
    b.open("BTCUSD", sig("SHORT", 105, 90), dec, PRODUCT, 1_000_900)
    b.manage({"BTCUSD": bars((100, 106, 89, 100))}, {})
    t = recent(S, Trade, SC)[0]
    assert t["reason"] == "stop" and abs(t["r"] + 1) < 1e-6


def test_paper_does_not_reprocess_old_bars_and_flatten(S):
    b = broker(S)
    dec = size_position(10_000, 0.01, 100, 95, 110, 1, 3, 0.005, 1.0)
    b.open("BTCUSD", sig(), dec, PRODUCT, 1_000_900)
    df = bars((100, 101, 99, 100))
    b.manage({"BTCUSD": df}, {})
    assert open_positions(S, SC)[0].checked_ts == 1_000_900
    b.flatten_all({"BTCUSD": 102}, "kill")
    assert open_positions(S, SC) == [] and recent(S, Trade, SC)[0]["reason"] == "kill"
