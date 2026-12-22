"""Historical candle download, validation and storage."""
import logging
import time

import pandas as pd
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from ..db import Candle

log = logging.getLogger(__name__)
TF_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
MAX_PER_REQUEST = 1500  # stay under the API's per-call candle limit


def fetch_history(client, symbol: str, tf: str, days: int) -> pd.DataFrame:
    step = TF_SECONDS[tf]
    end = int(time.time())
    cursor = end - days * 86400
    rows = []
    while cursor < end:
        chunk_end = min(cursor + MAX_PER_REQUEST * step, end)
        rows += client.candles(symbol, tf, cursor, chunk_end)
        cursor = chunk_end
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df.rename(columns={"time": "ts"})[["ts", "open", "high", "low", "close", "volume"]]
    return df.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)


def validate(df: pd.DataFrame, tf: str) -> list:
    """Return a list of data-quality problems (gaps, bad OHLC)."""
    if df.empty:
        return ["no data"]
    issues = []
    n_gaps = int((df["ts"].diff().dropna() > TF_SECONDS[tf]).sum())
    if n_gaps:
        issues.append(f"{n_gaps} gap(s) in series")
    bad = df[(df.high < df.low) | (df.high < df[["open", "close"]].max(axis=1))]
    if len(bad):
        issues.append(f"{len(bad)} candle(s) with inconsistent OHLC")
    return issues


def save(session_factory, symbol: str, tf: str, df: pd.DataFrame) -> int:
    if df.empty:
        return 0
    recs = [dict(symbol=symbol, timeframe=tf, **r) for r in df.to_dict("records")]
    with session_factory() as s:
        ins = (pg_insert if s.bind.dialect.name == "postgresql" else sqlite_insert)(Candle).values(recs)
        s.execute(ins.on_conflict_do_nothing(index_elements=["symbol", "timeframe", "ts"]))
        s.commit()
    return len(recs)


def load(session_factory, symbol: str, tf: str) -> pd.DataFrame:
    from sqlalchemy import select
    with session_factory() as s:
        rows = s.execute(select(Candle.ts, Candle.open, Candle.high, Candle.low,
                                Candle.close, Candle.volume)
                         .where(Candle.symbol == symbol, Candle.timeframe == tf)
                         .order_by(Candle.ts)).all()
    return pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])


def fetch_recent(client, symbol: str, tf: str, bars: int = 450) -> pd.DataFrame:
    """Latest `bars` candles (the last one may still be forming)."""
    end = int(time.time())
    rows = client.candles(symbol, tf, end - bars * TF_SECONDS[tf], end)
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df.rename(columns={"time": "ts"})[["ts", "open", "high", "low", "close", "volume"]]
    df = df.astype({"ts": "int64", "open": float, "high": float, "low": float,
                    "close": float, "volume": float})
    return df.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
