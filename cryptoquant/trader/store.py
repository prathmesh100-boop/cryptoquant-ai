"""DB helpers shared by the bots and the API. Everything customer-owned is addressed through a ``Scope``/uid."""
import json
import time
from dataclasses import dataclass

from sqlalchemy import desc, func, select

from ..db import AuditLog, EquitySnap, Event, KV, Position, Trade, UserKV


@dataclass(frozen=True)
class Scope:
    """Which slice of a user's data we are talking about: paper (acct 0) or one exchange account."""
    uid: int
    mode: str            # paper | live
    acct: int = 0        # exchange_accounts.id for live, 0 for paper

    @property
    def key(self) -> str:
        return f"{self.mode}:{self.acct}"


def skey(name: str, sc: Scope) -> str:
    """Per-scope key name, so paper state never leaks into live state (e.g. 'paused', peak equity)."""
    return f"{name}:{sc.key}"


# ---------------- platform KV ----------------
def kv_get(S, key, default=None):
    with S() as s:
        r = s.get(KV, key)
        return r.value if r is not None else default


def kv_set(S, key, value):
    with S() as s:
        s.merge(KV(key=key, value=str(value)))
        s.commit()


def jget(S, key, default=None):
    v = kv_get(S, key)
    try:
        return json.loads(v) if v else default
    except ValueError:
        return default


# ---------------- per-user KV ----------------
def ukv_get(S, uid, key, default=None):
    with S() as s:
        r = s.get(UserKV, (uid, key))
        return r.value if r is not None else default


def ukv_set(S, uid, key, value):
    with S() as s:
        s.merge(UserKV(user_id=uid, key=key, value=str(value)))
        s.commit()


def ujget(S, uid, key, default=None):
    v = ukv_get(S, uid, key)
    try:
        return json.loads(v) if v else default
    except ValueError:
        return default


# ---------------- events / audit ----------------
def log_event(S, uid, level, kind, message):
    with S() as s:
        s.add(Event(user_id=uid, ts=int(time.time()), level=level, kind=kind, message=str(message)))
        s.commit()


def audit(S, action, user_id=None, actor_id=None, detail=None, ip=None):
    with S() as s:
        s.add(AuditLog(ts=int(time.time()), user_id=user_id, actor_id=actor_id, action=action,
                       detail=detail or {}, ip=ip))
        s.commit()


# ---------------- trading data (scoped) ----------------
def _scoped(q, model, sc: Scope):
    return q.where(model.user_id == sc.uid, model.mode == sc.mode, model.account_id == sc.acct)


def open_positions(S, sc: Scope):
    with S() as s:
        return list(s.scalars(_scoped(select(Position), Position, sc).where(Position.status == "open")))


def snapshot_equity(S, sc: Scope, equity):
    with S() as s:
        s.add(EquitySnap(user_id=sc.uid, account_id=sc.acct, mode=sc.mode, ts=int(time.time()),
                         equity=float(equity)))
        s.commit()


def row_dict(o):
    return {c.name: getattr(o, c.name) for c in o.__table__.columns}


def recent(S, model, sc: Scope, limit=100):
    with S() as s:
        q = _scoped(select(model), model, sc)
        return [row_dict(r) for r in s.scalars(q.order_by(desc(model.id)).limit(limit))]


def recent_events(S, uid, limit=100):
    with S() as s:
        q = select(Event).where(Event.user_id == uid).order_by(desc(Event.id)).limit(limit)
        return [row_dict(r) for r in s.scalars(q)]


def trade_stats(S, sc: Scope) -> dict:
    with S() as s:
        t = list(s.scalars(_scoped(select(Trade), Trade, sc)))
    if not t:
        return dict(trades=0, win_rate=None, profit_factor=None, avg_r=None, total_pnl=0.0)
    wins = [x.pnl for x in t if x.pnl > 0]
    losses = [x.pnl for x in t if x.pnl <= 0]
    gl = -sum(losses)
    return dict(trades=len(t), win_rate=len(wins) / len(t),
                profit_factor=(sum(wins) / gl) if gl > 0 else None,
                avg_r=sum(x.r for x in t) / len(t), total_pnl=sum(x.pnl for x in t),
                best=max(x.pnl for x in t), worst=min(x.pnl for x in t))


def realized_pnl(S, sc: Scope) -> float:
    with S() as s:
        return float(s.scalar(_scoped(select(func.coalesce(func.sum(Trade.pnl), 0.0)), Trade, sc)) or 0.0)
