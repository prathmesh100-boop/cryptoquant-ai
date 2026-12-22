"""Position sizing and risk limits, shared by paper and live trading."""
import math
from dataclasses import dataclass, fields
from typing import Optional


@dataclass
class RiskConfig:
    risk_per_trade: float = 0.01       # fraction of equity risked to the stop
    leverage: float = 3.0
    maint_margin: float = 0.005
    max_open_positions: int = 2
    max_same_direction: int = 2        # BTC/ETH/SOL are correlated: 3 longs ~ 1 big bet
    daily_loss_limit: float = 0.03     # no new entries once down this much on the UTC day
    max_drawdown_halt: float = 0.15    # flatten everything and halt at this drawdown from peak
    trailing: bool = False             # NOT covered by the backtest; leave off until tested
    trail_after_r: float = 1.0
    trail_atr_mult: float = 2.0

    @classmethod
    def from_dict(cls, d: Optional[dict]):
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (d or {}).items() if k in names})


@dataclass
class Sizing:
    ok: bool
    reason: str = ""
    units: float = 0.0
    contracts: int = 0
    liq: float = 0.0
    margin: float = 0.0
    risk_amt: float = 0.0


def sgn(side: str) -> int:
    return 1 if side == "LONG" else -1


def size_position(equity, risk_pct, fill, stop, tp, s, leverage, mmr, contract_value=None) -> Sizing:
    risk_dist = s * (fill - stop)
    if risk_dist <= 0:
        return Sizing(False, "stop is on the wrong side of entry")
    if s * (tp - fill) <= 0:
        return Sizing(False, "target is on the wrong side of entry")
    liq = fill * (1 - s * (1 / leverage - mmr))
    if s * (stop - liq) <= 0:
        return Sizing(False, f"stop is beyond the liquidation price at {leverage}x")
    units = min(equity * risk_pct / risk_dist, equity * leverage / fill)
    contracts = 0
    if contract_value:
        contracts = math.floor(units / contract_value + 1e-9)
        if contracts < 1:
            return Sizing(False, "risk budget is below one contract")
        units = contracts * contract_value
    return Sizing(True, "", units, contracts, liq, units * fill / leverage, units * risk_dist)


class RiskManager:
    def __init__(self, cfg: RiskConfig):
        self.cfg = cfg

    def evaluate(self, symbol, side, ref_price, stop, tp, equity, open_positions,
                 day_pnl, day_start_equity, contract_value=None) -> Sizing:
        c = self.cfg
        if equity <= 0:
            return Sizing(False, "no equity available")
        if any(p.symbol == symbol for p in open_positions):
            return Sizing(False, "position already open on this symbol")
        if len(open_positions) >= c.max_open_positions:
            return Sizing(False, f"max open positions ({c.max_open_positions}) reached")
        if sum(1 for p in open_positions if p.side == side) >= c.max_same_direction:
            return Sizing(False, f"max same-direction positions ({c.max_same_direction}) reached")
        if day_start_equity > 0 and day_pnl <= -c.daily_loss_limit * day_start_equity:
            return Sizing(False, "daily loss limit reached")
        return size_position(equity, c.risk_per_trade, ref_price, stop, tp, sgn(side),
                             c.leverage, c.maint_margin, contract_value)

    def drawdown_breached(self, equity: float, peak: float) -> bool:
        return peak > 0 and equity < peak * (1 - self.cfg.max_drawdown_halt)


def trail_stop(side, entry, stop, initial_stop, bar_high, bar_low, atr, cfg: RiskConfig):
    """New (tighter) stop once price has moved trail_after_r in favour, else None."""
    if not cfg.trailing or atr is None or atr != atr:
        return None
    s = sgn(side)
    r0 = abs(entry - initial_stop)
    best = bar_high if s == 1 else bar_low
    if s * (best - entry) < cfg.trail_after_r * r0:
        return None
    cand = best - s * cfg.trail_atr_mult * atr
    cand = max(cand, entry) if s == 1 else min(cand, entry)     # never worse than breakeven
    new = max(stop, cand) if s == 1 else min(stop, cand)
    return new if new != stop else None
