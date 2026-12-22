"""Platform settings.

* ``config.yaml``  - non-secret platform defaults (symbol universe, strategy, default risk, limits).
* environment     - secrets and deployment (database, JWT secret, master encryption key, feature gates).

Per-user choices (mode, symbols, risk, exchange keys) live in the database, NOT here.
"""
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml
from dotenv import load_dotenv

load_dotenv()

# Base URLs confirmed by the official delta-rest-client README.
REST_URLS = {
    ("india", "live"): "https://api.india.delta.exchange",
    ("india", "testnet"): "https://cdn-ind.testnet.deltaex.org",
    ("global", "live"): "https://api.delta.exchange",
    ("global", "testnet"): "https://testnet-api.delta.exchange",
}
WS_URLS = {
    ("india", "live"): "wss://socket.india.delta.exchange",
    ("india", "testnet"): "wss://socket-ind.testnet.deltaex.org",   # verify; override with DELTA_WS_URL
    ("global", "live"): "wss://socket.delta.exchange",
    ("global", "testnet"): "wss://testnet-socket.delta.exchange",
}
REGIONS = ("india", "global")
ENVS = ("testnet", "live")

# Platform-enforced bounds on everything a user may change. [min, max], inclusive.
DEFAULT_LIMITS = {
    "risk_per_trade": [0.001, 0.02],
    "leverage": [1, 10],
    "max_open_positions": [1, 5],
    "max_same_direction": [1, 5],
    "daily_loss_limit": [0.005, 0.10],
    "max_drawdown_halt": [0.05, 0.30],
    "paper_equity": [100, 10_000_000],
    "live_capital_cap": [10, 1_000_000],
}
# The only risk keys a user may set. Everything else (maintenance margin, trailing) is platform-owned.
USER_RISK_FIELDS = ("risk_per_trade", "leverage", "max_open_positions", "max_same_direction",
                    "daily_loss_limit", "max_drawdown_halt")
INT_RISK_FIELDS = ("max_open_positions", "max_same_direction")

DEFAULT_PROMOTION = {
    "min_trades": 10,            # closed paper trades required before REAL-MONEY live
    "min_days": 7,               # days of paper history required before REAL-MONEY live
    "min_profit_factor": 0.0,    # 0 = not enforced
    "require_positive_pnl": False,
}


def rest_url_for(region: str, env: str) -> str:
    try:
        return REST_URLS[(region, env)]
    except KeyError:
        raise ValueError(f"unsupported exchange target: region={region!r} env={env!r}")


def ws_url_for(region: str, env: str) -> str:
    try:
        return WS_URLS[(region, env)]
    except KeyError:
        raise ValueError(f"unsupported exchange target: region={region!r} env={env!r}")


def _bool(v, default=False) -> bool:
    if v is None or v == "":
        return default
    return str(v).strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    # ---------------- platform (config.yaml) ----------------
    symbols: list = field(default_factory=lambda: ["BTCUSD", "ETHUSD", "SOLUSD"])   # symbol UNIVERSE
    timeframes: list = field(default_factory=lambda: ["15m"])
    trade_timeframe: str = "15m"
    history_days: int = 365
    stale_data_seconds: int = 30
    poll_seconds: int = 10
    use_websocket: bool = True
    rest_fallback_poll_seconds: int = 15
    max_signal_age_seconds: int = 150
    manual_exit_cooldown_seconds: int = 900
    paper_equity: float = 10_000.0           # default for NEW users
    live_capital_cap: float = 0.0            # default for NEW users (real money requires > 0)
    strategy: dict = field(default_factory=dict)      # platform-owned, identical for every user
    risk: dict = field(default_factory=dict)          # default risk for NEW users
    backtest: dict = field(default_factory=dict)
    wf_grid: dict = field(default_factory=dict)
    limits: dict = field(default_factory=lambda: {k: list(v) for k, v in DEFAULT_LIMITS.items()})
    promotion: dict = field(default_factory=lambda: dict(DEFAULT_PROMOTION))
    data_region: str = "india"               # public market-data source for PAPER bots
    data_env: str = "live"

    # ---------------- deployment (environment) ----------------
    database_url: str = "sqlite:///cryptoquant.db"
    jwt_secret: str = ""
    master_key: str = ""                     # Fernet key(s), comma separated for rotation: newest first
    token_ttl_minutes: int = 720
    allow_registration: bool = True
    allow_real_money: bool = False           # operator switch: no REAL-MONEY account can trade unless true
    cors_origins: list = field(default_factory=list)
    telegram_token: str = ""                 # platform Telegram bot; users supply only their chat id
    platform_egress_ip: str = ""             # shown to users so they can IP-whitelist their exchange key
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    max_bots_per_worker: int = 500
    db_pool_size: int = 20
    trust_proxy: bool = False                # honour X-Forwarded-For (only behind your own reverse proxy)

    # ---------------- legacy single-account (CLI diagnostics only) ----------------
    api_key: str = ""
    api_secret: str = ""
    env: str = "testnet"
    region: str = "india"
    ws_url_override: str = ""

    @property
    def rest_url(self) -> str:
        return rest_url_for(self.region, self.env)

    @property
    def ws_url(self) -> str:
        return self.ws_url_override or ws_url_for(self.region, self.env)

    @property
    def data_rest_url(self) -> str:
        return rest_url_for(self.data_region, self.data_env)

    def bounds(self, name: str):
        lo, hi = self.limits.get(name, DEFAULT_LIMITS[name])
        return lo, hi


def load_settings(path: Optional[str] = None) -> Settings:
    path = path or os.getenv("CQ_CONFIG", "config.yaml")
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) if Path(path).exists() else {}
    raw = raw or {}
    s = Settings(**{k: v for k, v in raw.items() if k in Settings.__dataclass_fields__ and k not in _ENV_ONLY})
    lim = {k: list(v) for k, v in DEFAULT_LIMITS.items()}
    for k, v in (raw.get("limits") or {}).items():
        if k in lim and isinstance(v, (list, tuple)) and len(v) == 2:
            lim[k] = list(v)
    s.limits = lim
    s.promotion = {**DEFAULT_PROMOTION, **(raw.get("promotion") or {})}
    e = os.getenv
    s.database_url = e("DATABASE_URL", s.database_url)
    s.jwt_secret = e("CQ_JWT_SECRET", "")
    s.master_key = e("CQ_MASTER_KEY", "")
    s.token_ttl_minutes = int(e("TOKEN_TTL_MINUTES", s.token_ttl_minutes))
    s.allow_registration = _bool(e("ALLOW_REGISTRATION"), True)
    s.allow_real_money = _bool(e("ALLOW_REAL_MONEY"), False)
    s.cors_origins = [o.strip() for o in e("CORS_ORIGINS", "").split(",") if o.strip()]
    s.telegram_token = e("TELEGRAM_BOT_TOKEN", "")
    s.platform_egress_ip = e("PLATFORM_EGRESS_IP", "")
    s.api_host = e("API_HOST", s.api_host)
    s.api_port = int(e("API_PORT", s.api_port))
    s.max_bots_per_worker = int(e("MAX_BOTS_PER_WORKER", s.max_bots_per_worker))
    s.db_pool_size = int(e("DB_POOL_SIZE", s.db_pool_size))
    s.trust_proxy = _bool(e("TRUST_PROXY"), False)
    s.data_region = e("DATA_REGION", s.data_region)
    s.data_env = e("DATA_ENV", s.data_env)
    # legacy / CLI diagnostics
    s.api_key, s.api_secret = e("DELTA_API_KEY", ""), e("DELTA_API_SECRET", "")
    s.env, s.region = e("DELTA_ENV", s.env), e("DELTA_REGION", s.region)
    s.ws_url_override = e("DELTA_WS_URL", "")
    if s.data_region not in REGIONS or s.data_env not in ENVS:
        raise ValueError("DATA_REGION must be india|global and DATA_ENV must be testnet|live")
    if s.trade_timeframe not in s.timeframes:
        s.timeframes = [*s.timeframes, s.trade_timeframe]
    return s


# keys that must never be read from config.yaml (they are deployment secrets / env-only)
_ENV_ONLY = {"database_url", "jwt_secret", "master_key", "api_key", "api_secret", "telegram_token",
             "allow_real_money", "allow_registration", "cors_origins", "platform_egress_ip",
             "api_host", "api_port", "env", "region", "ws_url_override", "trust_proxy"}


def validate_runtime(s: Settings) -> list:
    """Problems that must stop the API / worker from starting. Returns a list of messages."""
    problems = []
    if len(s.jwt_secret) < 32:
        problems.append("CQ_JWT_SECRET must be at least 32 characters (run: python -m cryptoquant.main gen-keys)")
    if not s.master_key:
        problems.append("CQ_MASTER_KEY is not set (run: python -m cryptoquant.main gen-keys)")
    else:
        try:
            from .security import Vault
            Vault(s.master_key)
        except Exception:
            problems.append("CQ_MASTER_KEY is not a valid Fernet key (run: python -m cryptoquant.main gen-keys)")
    return problems


def merged_bt(s: Settings, risk: Optional[dict] = None) -> dict:
    """Backtest config: fees/slippage from `backtest:`, risk settings from `risk:` (single source of truth)."""
    d = dict(s.backtest or {})
    r = risk if risk is not None else (s.risk or {})
    for k in ("risk_per_trade", "leverage", "maint_margin", "daily_loss_limit"):
        if k in r:
            d[k] = r[k]
    if "max_drawdown_halt" in r:
        d["max_dd_halt"] = r["max_drawdown_halt"]
    return d
