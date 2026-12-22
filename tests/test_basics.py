import pandas as pd
from cryptoquant.data.candles import validate
from cryptoquant.exchange.delta_client import sign


def test_sign_is_deterministic_and_hex():
    a = sign("secret", "GET", "1700000000", "/v2/orders", "?a=1", "")
    assert a == sign("secret", "GET", "1700000000", "/v2/orders", "?a=1", "")
    assert len(a) == 64


def test_validate_detects_gap_and_bad_ohlc():
    df = pd.DataFrame({"ts": [0, 900, 2700], "open": [1, 1, 1], "high": [2, 0.5, 2],
                       "low": [0.5, 0.9, 0.5], "close": [1, 1, 1], "volume": [1, 1, 1]})
    issues = validate(df, "15m")
    assert any("gap" in i for i in issues) and any("OHLC" in i for i in issues)
