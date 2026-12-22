"""Signal engine: Trend-Pullback core + optional confirmation filters.

Every rule is a vectorised boolean on CLOSED candles. A signal on bar t means
"enter at the open of bar t+1" (the backtester must honour that).
"""
from dataclasses import dataclass, fields
from typing import Optional

import numpy as np
import pandas as pd

from . import indicators as ind
from ..data.candles import TF_SECONDS


@dataclass
class StrategyParams:
    # --- core (always on) ---
    ema_fast: int = 20
    ema_mid: int = 50
    ema_slow: int = 200
    require_stack: bool = True      # ema20>ema50>ema200 (else only ema50>ema200)
    adx_len: int = 14
    adx_min: float = 20.0
    atr_len: int = 14
    atr_stop_mult: float = 2.0      # stop distance = mult * ATR
    rr: float = 2.0                 # take-profit = rr * stop distance
    max_stop_pct: float = 0.05      # skip trades whose stop is >5% away
    # --- optional filters (add only if they help out-of-sample) ---
    use_rsi: bool = False
    rsi_len: int = 14
    rsi_long_min: float = 50.0
    rsi_short_max: float = 50.0
    use_volume: bool = False
    volume_mult: float = 1.5
    use_vwap: bool = False
    use_htf: bool = False           # needs htf_df
    htf_timeframe: str = "1h"
    use_sweep: bool = False
    swing_k: int = 3
    sweep_window: int = 3
    use_funding: bool = False       # needs 'funding_rate' column
    max_funding: float = 0.0005     # skip longs above / shorts below -this (per interval)

    @classmethod
    def from_dict(cls, d: Optional[dict]):
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (d or {}).items() if k in names})


@dataclass
class Signal:
    ts: int
    side: str            # "LONG" | "SHORT"
    entry: float         # reference price (close of signal bar)
    stop: float
    take_profit: float
    reasons: list


def htf_trend(htf: pd.DataFrame, p: StrategyParams) -> pd.DataFrame:
    """+1/-1/0 trend per HTF candle, tagged with the time it becomes KNOWN (its close)."""
    t = pd.DataFrame({"avail_ts": htf["ts"] + TF_SECONDS[p.htf_timeframe]})
    f, m = ind.ema(htf["close"], p.ema_fast), ind.ema(htf["close"], p.ema_mid)
    t["htf_trend"] = np.where(f > m, 1, np.where(f < m, -1, 0))
    t.loc[m.isna(), "htf_trend"] = 0
    return t


def compute_features(df: pd.DataFrame, p: StrategyParams, tf: str,
                     htf_df: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    d = df.reset_index(drop=True).copy()
    d["ema_f"] = ind.ema(d["close"], p.ema_fast)
    d["ema_m"] = ind.ema(d["close"], p.ema_mid)
    d["ema_s"] = ind.ema(d["close"], p.ema_slow)
    d["adx"] = ind.adx(d, p.adx_len)
    d["atr"] = ind.atr(d, p.atr_len)
    d["rsi"] = ind.rsi(d["close"], p.rsi_len)
    d["vol_ratio"] = ind.volume_ratio(d["volume"])
    d["vwap"] = ind.vwap_daily(d)
    d["bull_sweep"], d["bear_sweep"] = ind.liquidity_sweeps(d, p.swing_k, p.sweep_window)
    if htf_df is not None:
        d["close_ts"] = d["ts"] + TF_SECONDS[tf]
        d = pd.merge_asof(d.sort_values("close_ts"),
                          htf_trend(htf_df, p).sort_values("avail_ts"),
                          left_on="close_ts", right_on="avail_ts", direction="backward")
        d["htf_trend"] = d["htf_trend"].fillna(0)
    return d


def generate_signals(df: pd.DataFrame, p: StrategyParams, tf: str,
                     htf_df: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    """Returns the feature frame plus: signal (+1 long, -1 short, 0), stop, take_profit."""
    if p.use_htf and htf_df is None:
        raise ValueError("use_htf=True requires htf_df")
    d = compute_features(df, p, tf, htf_df if p.use_htf else None)
    c = d["close"]

    up = (d.ema_m > d.ema_s) & ((d.ema_f > d.ema_m) if p.require_stack else True)
    dn = (d.ema_m < d.ema_s) & ((d.ema_f < d.ema_m) if p.require_stack else True)
    strong = d.adx >= p.adx_min
    # Trigger: pullback to/below the fast EMA, then close back through it.
    trig_long = (c.shift(1) <= d.ema_f.shift(1)) & (c > d.ema_f)
    trig_short = (c.shift(1) >= d.ema_f.shift(1)) & (c < d.ema_f)

    long_ok = up & strong & trig_long
    short_ok = dn & strong & trig_short

    if p.use_rsi:
        long_ok &= d.rsi >= p.rsi_long_min
        short_ok &= d.rsi <= p.rsi_short_max
    if p.use_volume:
        vol = d.vol_ratio >= p.volume_mult
        long_ok &= vol
        short_ok &= vol
    if p.use_vwap:
        long_ok &= c > d.vwap
        short_ok &= c < d.vwap
    if p.use_htf:
        long_ok &= d.htf_trend == 1
        short_ok &= d.htf_trend == -1
    if p.use_sweep:
        long_ok &= d.bull_sweep
        short_ok &= d.bear_sweep
    if p.use_funding and "funding_rate" in d:
        long_ok &= d.funding_rate <= p.max_funding
        short_ok &= d.funding_rate >= -p.max_funding

    risk = p.atr_stop_mult * d.atr
    sane = (risk / c) <= p.max_stop_pct
    long_ok &= sane & risk.notna()
    short_ok &= sane & risk.notna()

    d["signal"] = np.where(long_ok, 1, np.where(short_ok, -1, 0))
    d["stop"] = np.where(d.signal == 1, c - risk, np.where(d.signal == -1, c + risk, np.nan))
    d["take_profit"] = np.where(d.signal == 1, c + p.rr * risk,
                                np.where(d.signal == -1, c - p.rr * risk, np.nan))
    return d.sort_values("ts").reset_index(drop=True)


def latest_signal(df: pd.DataFrame, p: StrategyParams, tf: str,
                  htf_df: Optional[pd.DataFrame] = None) -> Optional[Signal]:
    """Signal on the last CLOSED candle in df (caller must exclude the forming candle)."""
    d = generate_signals(df, p, tf, htf_df)
    r = d.iloc[-1]
    if r.signal == 0:
        return None
    reasons = [f"EMA trend {'up' if r.signal == 1 else 'down'}", f"ADX {r.adx:.1f}",
               "pullback re-entry through EMA%d" % p.ema_fast, f"ATR {r.atr:.2f}"]
    for flag, label in [(p.use_rsi, f"RSI {r.rsi:.1f}"), (p.use_volume, f"vol x{r.vol_ratio:.1f}"),
                        (p.use_vwap, "VWAP side ok"), (p.use_htf, f"{p.htf_timeframe} trend agrees"),
                        (p.use_sweep, "liquidity sweep")]:
        if flag:
            reasons.append(label)
    return Signal(int(r.ts), "LONG" if r.signal == 1 else "SHORT",
                  float(r.close), float(r.stop), float(r.take_profit), reasons)
