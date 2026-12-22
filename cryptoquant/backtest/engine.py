"""Event-driven backtester for one symbol, one position at a time.

Assumptions (deliberately conservative):
  * Signal on bar t -> entry at OPEN of bar t+1, plus slippage.
  * If stop and take-profit are both inside one bar, the STOP is assumed hit first.
  * Stops are market orders (taker fee + slippage); gaps through the stop fill at the open.
  * Take-profit is a limit order (maker fee, no slippage, fills when price touches it).
  * Linear USD-margined contract: pnl = side * (exit - entry) * units.
  * Isolated margin = notional / leverage. Trades whose stop lies beyond the liquidation
    price are SKIPPED, so leverage can never put liquidation inside the stop.
  * Loss on any trade is capped at the margin posted (isolated margin).
  * Funding: uses a per-bar 'funding_rate' column if present (positive = longs pay),
    otherwise a constant assumed rate.
"""
from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

from ..data.candles import TF_SECONDS


@dataclass
class BTConfig:
    initial_equity: float = 10_000.0
    risk_per_trade: float = 0.01      # fraction of equity risked to the stop
    leverage: float = 5.0
    taker_fee: float = 0.0005         # PLACEHOLDER: verify against your Delta fee tier
    maker_fee: float = 0.0002         # PLACEHOLDER
    slippage_bps: float = 2.0         # per market fill
    maint_margin: float = 0.005       # PLACEHOLDER maintenance margin rate
    funding_per_8h: float = 0.0001    # used only when no funding_rate column
    daily_loss_limit: Optional[float] = 0.03   # no new entries after losing this much in a UTC day
    max_dd_halt: Optional[float] = 0.25        # flatten and stop trading at this drawdown
    max_hold_bars: Optional[int] = None
    allow_short: bool = True

    @classmethod
    def from_dict(cls, d):
        names = cls.__dataclass_fields__
        return cls(**{k: v for k, v in (d or {}).items() if k in names})


@dataclass
class BTResult:
    trades: pd.DataFrame
    equity: pd.Series          # mark-to-market per bar, indexed by ts
    equity_end: float
    halted: bool
    exposure: float            # fraction of bars with an open position


def align_funding(df: pd.DataFrame, funding: pd.DataFrame, tf: str) -> pd.DataFrame:
    """funding: columns ts (unix s), rate. Adds per-bar summed 'funding_rate'."""
    step = TF_SECONDS[tf]
    f = funding.sort_values("ts")
    cum = np.r_[0.0, np.cumsum(f["rate"].values)]
    lo = np.searchsorted(f["ts"].values, df["ts"].values, "left")
    hi = np.searchsorted(f["ts"].values, df["ts"].values + step, "left")
    out = df.copy()
    out["funding_rate"] = cum[hi] - cum[lo]
    return out


def _exit_check(pos, o, h, l, slip):
    s = pos["s"]
    gap_stop = o <= pos["stop"] if s == 1 else o >= pos["stop"]
    hit_stop = l <= pos["stop"] if s == 1 else h >= pos["stop"]
    hit_tp = h >= pos["tp"] if s == 1 else l <= pos["tp"]
    if gap_stop:
        return o * (1 - s * slip), "stop_gap", False
    if hit_stop:                                   # also wins if TP in same bar
        return pos["stop"] * (1 - s * slip), "stop", False
    if hit_tp:
        return pos["tp"], "tp", True
    return None


def run_backtest(sig: pd.DataFrame, cfg: BTConfig, tf: str, start: int = 0,
                 end: Optional[int] = None, equity0: Optional[float] = None) -> BTResult:
    """sig: output of generate_signals (needs ts/open/high/low/close/signal/stop/take_profit)."""
    end = len(sig) if end is None else end
    ts = sig["ts"].values
    o, h, l, c = (sig[k].values.astype(float) for k in ("open", "high", "low", "close"))
    sg, stp, tpv = sig["signal"].values, sig["stop"].values, sig["take_profit"].values
    fund = sig["funding_rate"].values if "funding_rate" in sig else None
    step = TF_SECONDS[tf]
    const_fund = cfg.funding_per_8h * step / 28_800
    slip = cfg.slippage_bps / 1e4

    equity = cfg.initial_equity if equity0 is None else equity0
    peak, halted, pos = equity, False, None
    day, day_start = None, equity
    trades, curve, bars_in = [], np.full(end - start, np.nan), 0

    def close_pos(i, price, reason, maker):
        nonlocal equity, pos
        s = pos["s"]
        gross = max(s * (price - pos["entry"]) * pos["units"], -pos["margin"])
        fee = abs(price) * pos["units"] * (cfg.maker_fee if maker else cfg.taker_fee)
        equity += gross - fee
        total_fees = pos["entry_fee"] + fee
        net = gross - total_fees - pos["funding"]
        trades.append(dict(entry_ts=pos["entry_ts"], exit_ts=int(ts[i]),
                           side="LONG" if s == 1 else "SHORT", entry=pos["entry"], exit=price,
                           units=pos["units"], gross=gross, fees=total_fees,
                           funding=pos["funding"], pnl=net, r=net / pos["risk_amt"],
                           bars=i - pos["entry_i"] + 1, reason=reason))
        pos = None

    for i in range(start, end):
        d = int(ts[i] // 86400)
        if d != day:
            day, day_start = d, equity

        # ---- entry at this bar's open, from the previous bar's signal ----
        if pos is None and not halted and i - 1 >= start and sg[i - 1] != 0 and equity > 0:
            s = int(sg[i - 1])
            blocked = cfg.daily_loss_limit and equity < day_start * (1 - cfg.daily_loss_limit)
            if not blocked and (s == 1 or cfg.allow_short):
                fill = o[i] * (1 + s * slip)
                stop, tp = stp[i - 1], tpv[i - 1]
                risk_dist = s * (fill - stop)
                liq = fill * (1 - s * (1 / cfg.leverage - cfg.maint_margin))
                ok = risk_dist > 0 and s * (tp - fill) > 0 and s * (stop - liq) > 0
                if ok:
                    risk_amt = equity * cfg.risk_per_trade
                    units = min(risk_amt / risk_dist, equity * cfg.leverage / fill)
                    notional = units * fill
                    efee = notional * cfg.taker_fee
                    equity -= efee
                    pos = dict(s=s, entry=fill, units=units, stop=stop, tp=tp, liq=liq,
                               margin=notional / cfg.leverage,
                               risk_amt=units * risk_dist if units < risk_amt / risk_dist else risk_amt,
                               entry_ts=int(ts[i]), entry_i=i, entry_fee=efee, funding=0.0)

        # ---- manage open position on this bar ----
        if pos is not None:
            bars_in += 1
            ex = _exit_check(pos, o[i], h[i], l[i], slip)
            if ex:
                close_pos(i, *ex[:2], ex[2])
            elif cfg.max_hold_bars and i - pos["entry_i"] + 1 >= cfg.max_hold_bars:
                close_pos(i, c[i] * (1 - pos["s"] * slip), "time", False)
            else:
                rate = fund[i] if fund is not None else const_fund
                pay = pos["s"] * pos["units"] * c[i] * rate    # positive: longs pay
                equity -= pay
                pos["funding"] += pay

        # ---- mark to market, drawdown halt, end of window ----
        mtm = equity + (pos["s"] * (c[i] - pos["entry"]) * pos["units"] if pos else 0.0)
        peak = max(peak, mtm)
        if cfg.max_dd_halt and mtm < peak * (1 - cfg.max_dd_halt) and not halted:
            halted = True
            if pos:
                close_pos(i, c[i] * (1 - pos["s"] * slip), "dd_halt", False)
                mtm = equity
        if pos is not None and i == end - 1:
            close_pos(i, c[i] * (1 - pos["s"] * slip), "end", False)
            mtm = equity
        curve[i - start] = mtm

    tdf = pd.DataFrame(trades)
    return BTResult(tdf, pd.Series(curve, index=ts[start:end]), equity, halted,
                    bars_in / max(end - start, 1))


def metrics(res: BTResult, tf: str, initial_equity: float) -> dict:
    t, eq = res.trades, res.equity.dropna()
    out = dict(trades=len(t), final_equity=round(res.equity_end, 2),
               total_return=res.equity_end / initial_equity - 1, halted=res.halted,
               exposure=res.exposure)
    dd = (eq / eq.cummax() - 1).min() if len(eq) else 0.0
    out["max_drawdown"] = float(dd)
    if len(t):
        wins, losses = t[t.pnl > 0], t[t.pnl <= 0]
        out.update(win_rate=len(wins) / len(t), avg_r=float(t.r.mean()),
                   avg_win_r=float(wins.r.mean()) if len(wins) else 0.0,
                   avg_loss_r=float(losses.r.mean()) if len(losses) else 0.0,
                   profit_factor=float(wins.pnl.sum() / -losses.pnl.sum()) if losses.pnl.sum() < 0 else float("inf"),
                   fees=float(t.fees.sum()), funding=float(t.funding.sum()))
    if len(eq) > 2:
        r = eq.pct_change().dropna()
        bars_per_year = 365 * 86400 / TF_SECONDS[tf]
        out["sharpe"] = float(r.mean() / r.std() * np.sqrt(bars_per_year)) if r.std() > 0 else 0.0
    return out
