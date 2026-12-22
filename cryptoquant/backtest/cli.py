import logging
import time
from pathlib import Path

import pandas as pd

from ..config import merged_bt
from ..data import candles
from ..strategy.engine import StrategyParams, generate_signals
from .engine import BTConfig, align_funding, metrics, run_backtest
from .walkforward import walk_forward

log = logging.getLogger(__name__)


def _fmt(m: dict) -> str:
    pct = {"total_return", "max_drawdown", "win_rate", "exposure"}
    return "\n".join(f"  {k:15s} {v:.2%}" if k in pct and isinstance(v, float) else
                     f"  {k:15s} {round(v, 3) if isinstance(v, float) else v}" for k, v in m.items())


def run(args, s, Session):
    sym = args.symbol or s.symbols[0]
    tf = args.tf or s.trade_timeframe
    p = StrategyParams.from_dict(s.strategy)
    cfg = BTConfig.from_dict(merged_bt(s))
    df = candles.load(Session, sym, tf)
    if len(df) and df.iloc[-1].ts + candles.TF_SECONDS[tf] > time.time():
        df = df.iloc[:-1]
    if len(df) < 500:
        print(f"Only {len(df)} candles for {sym} {tf}. Run `history` first (and raise history_days).")
        return
    if args.funding:
        df = align_funding(df, pd.read_csv(args.funding), tf)
    htf = candles.load(Session, sym, p.htf_timeframe) if (p.use_htf or "use_htf" in s.wf_grid) else None
    out = Path(args.out); out.mkdir(exist_ok=True)

    if args.cmd == "backtest":
        sig = generate_signals(df, p, tf, htf if p.use_htf else None)
        res = run_backtest(sig, cfg, tf)
        print(f"\n{sym} {tf}  {len(df)} candles\n{_fmt(metrics(res, tf, cfg.initial_equity))}")
        res.trades.to_csv(out / f"trades_{sym}_{tf}.csv", index=False)
    else:
        wf = walk_forward(df, tf, s.wf_grid, p, cfg, args.train_bars, args.test_bars, htf)
        print(f"\nWalk-forward {sym} {tf}: {wf['n_combos']} parameter sets per window")
        w = wf["windows"].drop(columns=["test_idx"], errors="ignore")
        print(w.to_string(index=False))
        print(f"\nOUT-OF-SAMPLE (stitched)\n{_fmt(wf['metrics'])}")
        print("\nIf in-sample return is far above out-of-sample, or the chosen params jump around "
              "between windows, the edge is probably overfit.")
        wf["trades"].to_csv(out / f"wf_trades_{sym}_{tf}.csv", index=False)
