"""Paper broker: simulated fills using the same fee/slippage/exit rules as the backtester.

Single-writer rule: only the owning user's bot thread calls into this class (the API goes through the command
mailbox), so no cross-process position locks are needed.
"""
import logging
import time
from decimal import ROUND_HALF_UP, Decimal

from ..backtest.engine import _exit_check
from ..db import Position, Trade
from ..strategy import indicators as ind
from .risk import sgn, trail_stop
from .store import Scope, log_event, open_positions, realized_pnl

log = logging.getLogger(__name__)


def fmt_price(price: float, tick: float) -> str:
    t = Decimal(str(tick))
    return str((Decimal(str(price)) / t).quantize(Decimal(1), rounding=ROUND_HALF_UP) * t)


class PaperBroker:
    mode = "paper"

    def __init__(self, S, sc: Scope, bt_cfg, risk_cfg, initial_equity, alerter, tf_seconds):
        if sc.mode != "paper":
            raise ValueError("PaperBroker needs a paper scope")
        self.S, self.sc, self.cfg, self.risk, self.initial = S, sc, bt_cfg, risk_cfg, initial_equity
        self.alerter, self.step = alerter, tf_seconds
        self.slip = bt_cfg.slippage_bps / 1e4
        self.const_fund = bt_cfg.funding_per_8h * tf_seconds / 28_800

    def set_products(self, products):      # interface parity with LiveBroker
        pass

    def sync(self):
        return []

    def equity(self, prices) -> float:
        eq = self.initial + realized_pnl(self.S, self.sc)
        for p in open_positions(self.S, self.sc):
            px = prices.get(p.symbol, p.entry)
            eq += sgn(p.side) * (px - p.entry) * p.units - p.entry_fee - p.funding
        return eq

    def open(self, symbol, sig, dec, product, now_ts):
        s = sgn(sig.side)
        fill = sig.entry * (1 + s * self.slip)
        if s * (fill - sig.stop) <= 0:
            return None
        fee = dec.units * fill * self.cfg.taker_fee
        pos = Position(user_id=self.sc.uid, account_id=0, mode="paper", symbol=symbol, product_id=product["id"],
                       side=sig.side, units=dec.units, contracts=dec.contracts, entry=fill, stop=sig.stop,
                       initial_stop=sig.stop, tp=sig.take_profit, liq=dec.liq, margin=dec.margin,
                       risk_amt=dec.risk_amt, entry_fee=fee, funding=0.0, entry_ts=now_ts,
                       signal_ts=sig.ts, checked_ts=sig.ts, status="open")
        with self.S() as db:
            db.add(pos)
            db.commit()
        msg = (f"[PAPER] OPEN {sig.side} {symbol} {dec.contracts} contracts @ {fill:.2f} "
               f"SL {sig.stop:.2f} TP {sig.take_profit:.2f} risk ${dec.risk_amt:.2f}")
        log_event(self.S, self.sc.uid, "info", "open", msg)
        self.alerter.send(msg)
        return pos

    def _close(self, pos, price, reason, maker, ts):
        s = sgn(pos.side)
        gross = max(s * (price - pos.entry) * pos.units, -pos.margin)
        fee = abs(price) * pos.units * (self.cfg.maker_fee if maker else self.cfg.taker_fee)
        fees = pos.entry_fee + fee
        net = gross - fees - pos.funding
        pos.status = "closed"
        with self.S() as db:
            db.merge(pos)
            db.add(Trade(user_id=self.sc.uid, account_id=0, mode="paper", symbol=pos.symbol, side=pos.side,
                         units=pos.units, entry=pos.entry, exit=price, entry_ts=pos.entry_ts, exit_ts=int(ts),
                         gross=gross, fees=fees, funding=pos.funding, pnl=net,
                         r=net / pos.risk_amt if pos.risk_amt else 0.0, reason=reason, estimated=False))
            db.commit()
        msg = f"[PAPER] CLOSE {pos.side} {pos.symbol} @ {price:.2f} ({reason}) PnL ${net:.2f}"
        log_event(self.S, self.sc.uid, "info", "close", msg)
        self.alerter.send(msg)

    def _load_open(self, pos_id):
        with self.S() as db:
            cur = db.get(Position, pos_id)
            if cur is None or cur.user_id != self.sc.uid or cur.mode != "paper" or cur.status != "open":
                return None
            db.expunge(cur)
            return cur

    def close_position(self, pos, mark_price: float, reason="manual", ts=None):
        """Close one PAPER position at a simulated taker fill."""
        pos_id = pos.id if hasattr(pos, "id") else int(pos)
        current = self._load_open(pos_id)
        if current is None:
            raise ValueError("PAPER position is no longer open")
        fill = float(mark_price) * (1 - sgn(current.side) * self.slip)
        self._close(current, fill, reason, False, int(ts or time.time()))
        return {"status": "closed", "position_id": pos_id, "exit_price": fill}

    def manage(self, candles, prices):
        for pos in open_positions(self.S, self.sc):
            current = self._load_open(pos.id)
            if current is None:
                continue
            df = candles.get(current.symbol)
            if df is None or df.empty:
                continue
            atr = ind.atr(df)
            closed = False
            for i in df.index[df.ts > current.checked_ts]:
                r = df.loc[i]
                side = sgn(current.side)
                ex = _exit_check({"s": side, "stop": current.stop, "tp": current.tp}, r.open, r.high, r.low,
                                 self.slip)
                if ex:
                    self._close(current, ex[0], ex[1], ex[2], int(r.ts) + self.step)
                    closed = True
                    break
                current.funding += side * current.units * r.close * self.const_fund
                new = trail_stop(current.side, current.entry, current.stop, current.initial_stop, r.high, r.low,
                                 atr.loc[i], self.risk)
                if new:
                    current.stop = new
                current.checked_ts = int(r.ts)
            if not closed:
                with self.S() as db:
                    db.merge(current)
                    db.commit()

    def flatten_all(self, prices, reason="kill"):
        for pos in open_positions(self.S, self.sc):
            current = self._load_open(pos.id)
            if current is None:
                continue
            px = prices.get(current.symbol, current.entry) * (1 - sgn(current.side) * self.slip)
            self._close(current, px, reason, False, time.time())

    def cancel_order(self, order_id):         # paper never holds real orders; kept for interface parity
        return {"id": order_id, "status": "cancelled", "confirmed": True}
