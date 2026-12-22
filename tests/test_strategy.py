import numpy as np
import pandas as pd

from cryptoquant.strategy import indicators as ind
from cryptoquant.strategy.engine import StrategyParams, generate_signals


def make_df(n=600, seed=1, drift=0.0006, vol=0.004, step=900):
    rng = np.random.default_rng(seed)
    r = rng.normal(drift, vol, n)
    close = 100 * np.exp(np.cumsum(r))
    open_ = np.r_[close[0], close[:-1]]
    hi = np.maximum(open_, close) * (1 + rng.uniform(0, 0.003, n))
    lo = np.minimum(open_, close) * (1 - rng.uniform(0, 0.003, n))
    return pd.DataFrame({"ts": 1_700_000_000 + np.arange(n) * step, "open": open_,
                         "high": hi, "low": lo, "close": close,
                         "volume": rng.uniform(50, 150, n)})


def test_rsi_bounds_and_trend():
    s = pd.Series(np.linspace(1, 100, 200))
    r = ind.rsi(s).dropna()
    assert (r <= 100).all() and r.iloc[-1] > 90


def test_atr_positive_adx_bounded():
    df = make_df()
    assert (ind.atr(df).dropna() > 0).all()
    a = ind.adx(df).dropna()
    assert ((a >= 0) & (a <= 100)).all()


def test_signals_have_sane_stops_and_rr():
    p = StrategyParams()
    d = generate_signals(make_df(), p, "15m")
    longs, shorts = d[d.signal == 1], d[d.signal == -1]
    assert len(longs) + len(shorts) > 0
    assert (longs.stop < longs.close).all() and (longs.take_profit > longs.close).all()
    assert (shorts.stop > shorts.close).all() and (shorts.take_profit < shorts.close).all()
    risk = (longs.close - longs.stop)
    assert np.allclose((longs.take_profit - longs.close) / risk, p.rr)


def test_no_lookahead_signals_identical_on_truncated_data():
    """Signals computed on a prefix must equal the same bars computed on full data."""
    p = StrategyParams(use_volume=True, use_vwap=True, use_sweep=True, use_rsi=True)
    full = make_df(700)
    a = generate_signals(full, p, "15m")["signal"].values
    cut = 450
    b = generate_signals(full.iloc[:cut], p, "15m")["signal"].values
    assert (a[:cut] == b).all()


def test_htf_only_uses_closed_candles():
    p = StrategyParams(use_htf=True, htf_timeframe="1h")
    ltf = make_df(800, step=900)
    htf = make_df(200, step=3600, seed=5)
    htf["ts"] = ltf["ts"].iloc[0] + np.arange(200) * 3600
    full = generate_signals(ltf, p, "15m", htf)["signal"].values
    # remove the last HTF candles: earlier LTF signals must not change
    cut_ts = ltf["ts"].iloc[500]
    part = generate_signals(ltf.iloc[:500], p, "15m", htf[htf.ts + 3600 <= cut_ts])["signal"].values
    assert (full[:500] == part).all()
