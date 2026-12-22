"""Pure indicator functions. All use only current and past data (no lookahead)."""
import numpy as np
import pandas as pd


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = up / dn.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.where(dn != 0, 100.0).where(up.notna())


def true_range(df: pd.DataFrame) -> pd.Series:
    pc = df["close"].shift(1)
    return pd.concat([df["high"] - df["low"],
                      (df["high"] - pc).abs(),
                      (df["low"] - pc).abs()], axis=1).max(axis=1)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    return true_range(df).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def adx(df: pd.DataFrame, n: int = 14) -> pd.Series:
    up = df["high"].diff()
    dn = -df["low"].diff()
    plus_dm = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=df.index)
    minus_dm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=df.index)
    a = atr(df, n)
    pdi = 100 * plus_dm.ewm(alpha=1 / n, adjust=False, min_periods=n).mean() / a
    mdi = 100 * minus_dm.ewm(alpha=1 / n, adjust=False, min_periods=n).mean() / a
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def vwap_daily(df: pd.DataFrame) -> pd.Series:
    """VWAP that resets each UTC day. Needs 'ts' (unix seconds)."""
    day = pd.to_datetime(df["ts"], unit="s", utc=True).dt.date
    tp = (df["high"] + df["low"] + df["close"]) / 3
    pv = (tp * df["volume"]).groupby(day).cumsum()
    v = df["volume"].groupby(day).cumsum()
    return pv / v.replace(0, np.nan)


def volume_ratio(volume: pd.Series, n: int = 20) -> pd.Series:
    """Current volume / average of the PREVIOUS n bars."""
    return volume / volume.rolling(n, min_periods=n).mean().shift(1)


def confirmed_swing_levels(df: pd.DataFrame, k: int = 3):
    """Last confirmed swing high/low. A pivot at bar i needs k bars on each side,
    so it only becomes known at bar i+k (shifted to avoid lookahead)."""
    w = 2 * k + 1
    piv_hi = df["high"].where(df["high"] == df["high"].rolling(w, center=True).max())
    piv_lo = df["low"].where(df["low"] == df["low"].rolling(w, center=True).min())
    return piv_hi.shift(k).ffill(), piv_lo.shift(k).ffill()


def liquidity_sweeps(df: pd.DataFrame, k: int = 3, window: int = 3):
    """Sweep = wick takes out the last confirmed swing level, then the bar
    closes back inside. Returns (bull_sweep, bear_sweep) booleans, true if one
    occurred within the last `window` bars.
      bull: low < swing_low  and close > swing_low   (stops below grabbed, reclaimed)
      bear: high > swing_high and close < swing_high
    """
    sh, sl = confirmed_swing_levels(df, k)
    sh_prev, sl_prev = sh.shift(1), sl.shift(1)  # level known before this bar
    bull = (df["low"] < sl_prev) & (df["close"] > sl_prev)
    bear = (df["high"] > sh_prev) & (df["close"] < sh_prev)
    return (bull.rolling(window, min_periods=1).max().astype(bool),
            bear.rolling(window, min_periods=1).max().astype(bool))
