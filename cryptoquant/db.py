"""Database models (SQLite locally, Postgres in production).

Multi-tenancy rule: every row that belongs to a customer carries ``user_id``, and every query that touches such
rows MUST filter on it. Trading rows additionally carry ``account_id`` (0 = paper, otherwise the exchange account
id) so that paper history, testnet history and real-money history never mix.
"""
from sqlalchemy import (JSON, BigInteger, Boolean, Column, Float, ForeignKey, Index, Integer, String, Text,
                        UniqueConstraint, create_engine, event)
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()


# ============================================================ platform / shared
class Candle(Base):
    __tablename__ = "candles"
    id = Column(Integer, primary_key=True)
    symbol = Column(String(32), index=True)
    timeframe = Column(String(8), index=True)
    ts = Column(BigInteger, index=True)           # candle open time, unix seconds
    open = Column(Float); high = Column(Float); low = Column(Float)
    close = Column(Float); volume = Column(Float)
    __table_args__ = (UniqueConstraint("symbol", "timeframe", "ts"),)


class KV(Base):
    """Platform-level key/value (supervisor heartbeats, global halt flag). Never customer data."""
    __tablename__ = "kv"
    key = Column(String(100), primary_key=True)
    value = Column(Text)


# ============================================================ identity
class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(16), nullable=False, default="user")            # user | admin
    status = Column(String(16), nullable=False, default="active")        # active | suspended
    token_version = Column(Integer, nullable=False, default=0)           # bump = revoke all sessions
    failed_logins = Column(Integer, nullable=False, default=0)
    locked_until = Column(BigInteger, nullable=False, default=0)
    created_at = Column(BigInteger, nullable=False)
    last_login_at = Column(BigInteger)
    terms_accepted_at = Column(BigInteger)


class ExchangeAccount(Base):
    """A customer's own exchange API key. Key and secret are Fernet-encrypted; neither is ever returned by the API."""
    __tablename__ = "exchange_accounts"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    label = Column(String(64), nullable=False)
    exchange = Column(String(16), nullable=False, default="delta")
    region = Column(String(8), nullable=False)                           # india | global
    env = Column(String(8), nullable=False)                              # testnet | live
    api_key_enc = Column(Text, nullable=False)
    api_secret_enc = Column(Text, nullable=False)
    key_hint = Column(String(16), default="")                            # "…ab12" for display
    status = Column(String(16), nullable=False, default="unverified")    # unverified | verified | failed
    last_verified_at = Column(BigInteger)
    last_error = Column(Text, default="")
    no_withdraw_attested = Column(Boolean, nullable=False, default=False)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)
    __table_args__ = (UniqueConstraint("user_id", "label", name="uq_account_label"),)


class BotSettings(Base):
    """One row per user: how that user's bot behaves. The supervisor reads it; the API writes it."""
    __tablename__ = "bot_settings"
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    mode = Column(String(8), nullable=False, default="paper")            # paper | live
    live_account_id = Column(Integer)                                    # exchange account used in LIVE mode
    symbols = Column(JSON, nullable=False)
    risk = Column(JSON, nullable=False)
    paper_equity = Column(Float, nullable=False, default=10_000.0)
    live_capital_cap = Column(Float, nullable=False, default=0.0)
    telegram_chat_id = Column(String(32), nullable=False, default="")
    version = Column(Integer, nullable=False, default=1)                 # bump = bot hot-reloads settings
    promoted_at = Column(BigInteger)                                     # last paper -> live switch
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)
    lease_owner = Column(String(96))                                     # supervisor worker running this bot
    lease_expires = Column(BigInteger, nullable=False, default=0)


# ============================================================ per-customer trading data
class Order(Base):
    __tablename__ = "orders"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, nullable=False, index=True)
    account_id = Column(Integer, nullable=False, default=0)
    client_order_id = Column(String(64), unique=True)   # idempotency key (embeds the user id, so globally unique)
    exchange_order_id = Column(String(64))
    symbol = Column(String(32)); side = Column(String(8))
    size = Column(Float); price = Column(Float); status = Column(String(16))
    kind = Column(String(16))                            # entry | stop | tp | close
    mode = Column(String(8))
    created_at = Column(BigInteger)


class Position(Base):
    __tablename__ = "positions"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, nullable=False, index=True)
    account_id = Column(Integer, nullable=False, default=0)
    mode = Column(String(8), index=True)                 # paper | live
    symbol = Column(String(32), index=True)
    product_id = Column(Integer)
    side = Column(String(8))                             # LONG | SHORT
    units = Column(Float); contracts = Column(Integer)
    entry = Column(Float); stop = Column(Float); initial_stop = Column(Float); tp = Column(Float)
    liq = Column(Float); margin = Column(Float); risk_amt = Column(Float)
    entry_fee = Column(Float, default=0.0); funding = Column(Float, default=0.0)
    entry_ts = Column(BigInteger); signal_ts = Column(BigInteger); checked_ts = Column(BigInteger)
    status = Column(String(8), default="open", index=True)
    stop_order_id = Column(String(64)); tp_order_id = Column(String(64))
    __table_args__ = (Index("ix_pos_scope", "user_id", "mode", "account_id", "status"),)


class Trade(Base):
    __tablename__ = "trades"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, nullable=False, index=True)
    account_id = Column(Integer, nullable=False, default=0)
    mode = Column(String(8), index=True)
    symbol = Column(String(32)); side = Column(String(8)); units = Column(Float)
    entry = Column(Float); exit = Column(Float)
    entry_ts = Column(BigInteger); exit_ts = Column(BigInteger)
    gross = Column(Float); fees = Column(Float); funding = Column(Float)
    pnl = Column(Float); r = Column(Float); reason = Column(String(16))
    estimated = Column(Boolean, default=False)
    __table_args__ = (Index("ix_trade_scope", "user_id", "mode", "account_id"),)


class SignalLog(Base):
    __tablename__ = "signals"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, nullable=False, index=True)
    account_id = Column(Integer, nullable=False, default=0)
    mode = Column(String(8)); symbol = Column(String(32)); timeframe = Column(String(8))
    ts = Column(BigInteger); side = Column(String(8))
    entry = Column(Float); stop = Column(Float); tp = Column(Float)
    action = Column(String(16)); reason = Column(Text)
    __table_args__ = (UniqueConstraint("user_id", "mode", "account_id", "symbol", "timeframe", "ts"),)  # dedupe


class Event(Base):
    __tablename__ = "events"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, nullable=False, default=0, index=True)     # 0 = platform event
    ts = Column(BigInteger, index=True)
    level = Column(String(8)); kind = Column(String(24)); message = Column(Text)


class EquitySnap(Base):
    __tablename__ = "equity_snaps"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, nullable=False, index=True)
    account_id = Column(Integer, nullable=False, default=0)
    mode = Column(String(8), index=True)
    ts = Column(BigInteger, index=True)
    equity = Column(Float)


class UserKV(Base):
    """Per-user bot state (trading state, heartbeat, peak equity ...). Isolated by user_id."""
    __tablename__ = "user_kv"
    user_id = Column(Integer, primary_key=True)
    key = Column(String(100), primary_key=True)
    value = Column(Text)


class Command(Base):
    """API -> bot mailbox. Only the user's own bot thread mutates that user's trading state, so there are no
    cross-process races: the API enqueues a command, the bot executes it, the API reads the result."""
    __tablename__ = "commands"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, nullable=False, index=True)
    kind = Column(String(24), nullable=False)       # pause | resume | kill | close_position | close_all | cancel_order
    payload = Column(JSON, nullable=False, default=dict)
    status = Column(String(12), nullable=False, default="pending", index=True)   # pending|running|done|failed|expired
    result = Column(JSON)
    created_at = Column(BigInteger, nullable=False)
    done_at = Column(BigInteger)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id = Column(Integer, primary_key=True)
    ts = Column(BigInteger, nullable=False, index=True)
    user_id = Column(Integer, index=True)           # whose data was affected
    actor_id = Column(Integer)                      # who did it (differs for admin actions)
    action = Column(String(40), nullable=False, index=True)
    detail = Column(JSON)
    ip = Column(String(64))


# ============================================================ engine / session
def make_session(url: str, pool_size: int = 20):
    kw = {"pool_pre_ping": True}
    is_sqlite = url.startswith("sqlite")
    if is_sqlite:
        kw["connect_args"] = {"check_same_thread": False, "timeout": 30}
    else:
        kw.update(pool_size=pool_size, max_overflow=pool_size, pool_recycle=1800)
    engine = create_engine(url, **kw)
    if is_sqlite:
        @event.listens_for(engine, "connect")
        def _pragmas(dbapi_conn, _):          # WAL = readers do not block the single writer (API vs workers)
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=30000")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)
