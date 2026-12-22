"""Walk-forward validation: optimise on a train window, trade the NEXT unseen window.

Signals are computed once per parameter set over the whole series. This is valid
because the signal engine is verified lookahead-free (prefix test), and each
window's backtest only sees its own slice.
"""
import itertools
from dataclasses import asdict, replace

import numpy as np
import pandas as pd

from ..strategy.engine import StrategyParams, generate_signals
from .engine import BTConfig, metrics, run_backtest


def score(m: dict, min_trades: int) -> float:
    """Return / drawdown. Windows with too few trades are rejected."""
    if m["trades"] < min_trades:
        return -np.inf
    return m["total_return"] / max(abs(m["max_drawdown"]), 0.01)


def walk_forward(df, tf, grid: dict, base: StrategyParams, cfg: BTConfig,
                 train_bars: int, test_bars: int, htf_df=None, min_trades: int = 15):
    keys = list(grid)
    combos = [dict(zip(keys, v)) for v in itertools.product(*grid.values())]
    sigs = []
    for c in combos:
        p = replace(base, **c)
        sigs.append(generate_signals(df, p, tf, htf_df if p.use_htf else None))

    n, equity, rows, trade_parts, curves = len(df), cfg.initial_equity, [], [], []
    exp_bars = 0.0
    start = 0
    while start + train_bars + test_bars <= n:
        a, b, e = start, start + train_bars, start + train_bars + test_bars
        best, best_s, best_m = None, -np.inf, None
        for k, sig in enumerate(sigs):
            m = metrics(run_backtest(sig, cfg, tf, a, b), tf, cfg.initial_equity)
            sc = score(m, min_trades)
            if sc > best_s:
                best, best_s, best_m = k, sc, m
        row = dict(train_start=int(df.ts.iloc[a]), test_start=int(df.ts.iloc[b]),
                   test_end=int(df.ts.iloc[e - 1]), test_idx=(b, e))
        if best is None:
            row.update(params=None, train_score=None, train_trades=best_m["trades"] if best_m else 0,
                       test_return=0.0, test_trades=0)
        else:
            res = run_backtest(sigs[best], cfg, tf, b, e, equity0=equity)
            tm = metrics(res, tf, equity)
            row.update(params=combos[best], train_score=round(best_s, 2),
                       train_return=best_m["total_return"], train_trades=best_m["trades"],
                       test_return=tm["total_return"], test_trades=tm["trades"],
                       test_maxdd=tm["max_drawdown"])
            equity = res.equity_end
            exp_bars += res.exposure * test_bars
            trade_parts.append(res.trades)
            curves.append(res.equity)
        rows.append(row)
        start += test_bars

    trades = pd.concat(trade_parts, ignore_index=True) if trade_parts else pd.DataFrame()
    curve = pd.concat(curves) if curves else pd.Series(dtype=float)
    from .engine import BTResult
    oos = BTResult(trades, curve, equity, False, exp_bars / max(len(curve), 1))
    return dict(windows=pd.DataFrame(rows), trades=trades, equity=curve,
                metrics=metrics(oos, tf, cfg.initial_equity), n_combos=len(combos))
