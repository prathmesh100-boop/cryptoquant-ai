from types import SimpleNamespace as NS

from cryptoquant.trader.risk import RiskConfig, RiskManager, size_position, trail_stop


def test_sizing_matches_backtester_example():
    z = size_position(10_000, 0.01, 100, 95, 110, 1, 10, 0.005)
    assert z.ok and abs(z.units - 20) < 1e-9 and abs(z.risk_amt - 100) < 1e-9


def test_rejects_stop_beyond_liquidation():
    z = size_position(10_000, 0.01, 100, 95, 110, 1, 25, 0.005)
    assert not z.ok and "liquidation" in z.reason


def test_contracts_floor_and_minimum():
    z = size_position(10_000, 0.01, 100, 95, 110, 1, 10, 0.005, contract_value=3.0)
    assert z.contracts == 6 and abs(z.units - 18) < 1e-9
    tiny = size_position(100, 0.01, 100, 95, 110, 1, 10, 0.005, contract_value=1.0)
    assert not tiny.ok


def test_short_sizing_and_wrong_side():
    assert size_position(10_000, 0.01, 100, 105, 90, -1, 5, 0.005).ok
    assert not size_position(10_000, 0.01, 100, 105, 110, -1, 5, 0.005).ok


def test_portfolio_limits():
    rm = RiskManager(RiskConfig(max_open_positions=2, max_same_direction=1, daily_loss_limit=0.03))
    pos = [NS(symbol="ETHUSD", side="LONG")]
    args = dict(ref_price=100, stop=95, tp=110, equity=10_000, day_pnl=0, day_start_equity=10_000)
    assert not rm.evaluate("BTCUSD", "LONG", open_positions=pos, **args).ok      # same-direction cap
    assert rm.evaluate("BTCUSD", "SHORT", open_positions=[NS(symbol="ETHUSD", side="LONG")],
                       **{**args, "stop": 105, "tp": 90}).ok
    assert not rm.evaluate("ETHUSD", "SHORT", open_positions=pos, **{**args, "stop": 105, "tp": 90}).ok
    assert not rm.evaluate("BTCUSD", "SHORT", open_positions=[],
                           **{**args, "stop": 105, "tp": 90, "day_pnl": -301}).ok   # daily loss


def test_drawdown_and_trail():
    rm = RiskManager(RiskConfig(max_drawdown_halt=0.15))
    assert rm.drawdown_breached(8_400, 10_000) and not rm.drawdown_breached(9_000, 10_000)
    cfg = RiskConfig(trailing=True, trail_after_r=1.0, trail_atr_mult=2.0)
    assert trail_stop("LONG", 100, 95, 95, 103, 99, 1.0, cfg) is None       # not yet +1R
    new = trail_stop("LONG", 100, 95, 95, 108, 104, 1.0, cfg)
    assert new == 106                                                       # 108 - 2*ATR
    assert trail_stop("LONG", 100, 95, 95, 108, 104, 1.0, RiskConfig(trailing=False)) is None
