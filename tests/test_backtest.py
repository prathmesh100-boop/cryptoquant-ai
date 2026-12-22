import numpy as np
import pandas as pd

from cryptoquant.backtest.engine import BTConfig, run_backtest
from cryptoquant.backtest.walkforward import walk_forward
from cryptoquant.strategy.engine import StrategyParams
from tests.test_strategy import make_df

BASE = 86400 * 20000
ZERO = dict(taker_fee=0, maker_fee=0, slippage_bps=0, funding_per_8h=0,
            max_dd_halt=None, daily_loss_limit=None)


def frame(rows):
    """rows: (open, high, low, close, signal, stop, tp)"""
    d = pd.DataFrame(rows, columns=["open", "high", "low", "close", "signal", "stop", "take_profit"])
    d.insert(0, "ts", BASE + np.arange(len(d)) * 900)
    return d


def cfg(**kw):
    return BTConfig(**{**ZERO, "leverage": 10, **kw})


def long_sig(*bars):
    return frame([(100, 100, 100, 100, 1, 95, 110), *bars])


def test_take_profit_is_two_R_and_enters_at_next_open():
    r = run_backtest(long_sig((100, 111, 99, 110, 0, np.nan, np.nan)), cfg(), "15m")
    t = r.trades.iloc[0]
    assert t.entry == 100 and t.reason == "tp"
    assert abs(t.pnl - 200) < 1e-6 and abs(t.r - 2) < 1e-6


def test_entry_uses_next_open_not_signal_close():
    r = run_backtest(long_sig((101, 112, 100, 111, 0, np.nan, np.nan)), cfg(), "15m")
    assert r.trades.iloc[0].entry == 101


def test_stop_wins_when_both_hit_in_same_bar():
    r = run_backtest(long_sig((100, 111, 94, 100, 0, np.nan, np.nan)), cfg(), "15m")
    t = r.trades.iloc[0]
    assert t.reason == "stop" and abs(t.r + 1) < 1e-6


def test_trade_skipped_when_stop_beyond_liquidation():
    r = run_backtest(long_sig((100, 111, 99, 110, 0, np.nan, np.nan)), cfg(leverage=25), "15m")
    assert len(r.trades) == 0


def test_gap_through_stop_fills_at_open_and_loss_capped_at_margin():
    bars = [(100, 101, 99, 100, 0, np.nan, np.nan), (90, 91, 89, 90, 0, np.nan, np.nan)]
    r = run_backtest(long_sig(*bars), cfg(), "15m")
    t = r.trades.iloc[0]
    assert t.reason == "stop_gap" and t.exit == 90
    assert t.pnl >= -2000 / 10 - 1e-6      # never worse than margin


def test_fees_and_slippage_reduce_pnl():
    free = run_backtest(long_sig((100, 111, 99, 110, 0, np.nan, np.nan)), cfg(), "15m").trades.iloc[0].pnl
    cost = run_backtest(long_sig((100, 111, 99, 110, 0, np.nan, np.nan)),
                        cfg(taker_fee=0.001, maker_fee=0.0005, slippage_bps=5), "15m").trades.iloc[0]
    assert cost.pnl < free and cost.fees > 0


def test_funding_charged_to_longs():
    bars = [(100, 101, 99, 100, 0, np.nan, np.nan)] * 3 + [(100, 111, 99, 110, 0, np.nan, np.nan)]
    r = run_backtest(long_sig(*bars), cfg(funding_per_8h=0.01), "15m")
    assert r.trades.iloc[0].funding > 0


def test_daily_loss_limit_blocks_third_entry():
    stop_bar = (100, 100.5, 94, 95, 0, np.nan, np.nan)
    sig_bar = (100, 100, 100, 100, 1, 95, 110)
    r = run_backtest(frame([sig_bar, stop_bar, sig_bar, stop_bar, sig_bar,
                            (100, 100.5, 94, 95, 0, np.nan, np.nan)]),
                     cfg(risk_per_trade=0.02, daily_loss_limit=0.03), "15m")
    assert len(r.trades) == 2


def test_short_mirrors_long():
    rows = [(100, 100, 100, 100, -1, 105, 90), (100, 101, 89, 90, 0, np.nan, np.nan)]
    t = run_backtest(frame(rows), cfg(), "15m").trades.iloc[0]
    assert t.side == "SHORT" and abs(t.r - 2) < 1e-6


def test_walk_forward_windows_do_not_overlap():
    df = make_df(3000, seed=3, drift=0.0002)
    wf = walk_forward(df, "15m", {"adx_min": [15, 25], "rr": [1.5, 2.0]}, StrategyParams(),
                      BTConfig(), train_bars=1200, test_bars=600, min_trades=3)
    w = wf["windows"]
    assert len(w) == 3
    assert (w.test_start.values[1:] > w.test_end.values[:-1]).all()
    assert (w.test_start > w.train_start).all()
