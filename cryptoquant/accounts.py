"""Customer accounts: registration, authentication, exchange-key verification and settings validation.

Pure service functions (no FastAPI) so they are easy to unit-test and reuse from the CLI.
"""
import math
import re
import time
from typing import Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .config import ENVS, INT_RISK_FIELDS, REGIONS, USER_RISK_FIELDS, Settings, rest_url_for
from .db import BotSettings, ExchangeAccount, User
from .exchange.delta_client import DeltaClient
from .security import (burn_password_time, check_password_policy, hash_password, mask_key, normalize_email,
                       valid_email, verify_password)
from .trader.risk import RiskConfig

MAX_FAILED_LOGINS = 5
LOCKOUT_SECONDS = 15 * 60
MAX_ACCOUNTS_PER_USER = 5
_CHAT_ID = re.compile(r"^-?\d{1,20}$")


class AccountError(ValueError):
    """A problem the user can fix; the message is safe to show them."""


class AuthFailed(Exception):
    pass


class Locked(Exception):
    def __init__(self, seconds):
        super().__init__("locked")
        self.seconds = seconds


def now() -> int:
    return int(time.time())


# ====================================================================== users
def default_risk(s: Settings) -> dict:
    base = RiskConfig()
    cfg = {**{k: getattr(base, k) for k in USER_RISK_FIELDS}, **{k: v for k, v in (s.risk or {}).items()
                                                                 if k in USER_RISK_FIELDS}}
    return {k: (int(v) if k in INT_RISK_FIELDS else float(v)) for k, v in cfg.items()}


def create_user(S, s: Settings, email: str, password: str, role: str = "user",
                accept_terms: bool = True) -> User:
    email = normalize_email(email)
    if not valid_email(email):
        raise AccountError("Enter a valid email address.")
    problem = check_password_policy(password, email)
    if problem:
        raise AccountError(problem)
    if not accept_terms:
        raise AccountError("You must accept the risk disclosure and terms to create an account.")
    t = now()
    try:
        with S() as db:
            u = User(email=email, password_hash=hash_password(password), role=role, status="active",
                     created_at=t, terms_accepted_at=t)
            db.add(u)
            db.flush()
            db.add(BotSettings(user_id=u.id, mode="paper", symbols=list(s.symbols), risk=default_risk(s),
                               paper_equity=float(s.paper_equity), live_capital_cap=float(s.live_capital_cap),
                               version=1, created_at=t, updated_at=t, lease_expires=0))
            db.commit()
            db.refresh(u)
            return u
    except IntegrityError:
        raise AccountError("An account with this email already exists.")


def authenticate(S, email: str, password: str) -> User:
    """Return the user, or raise AuthFailed / Locked. Same error and similar timing for unknown email."""
    email = normalize_email(email)
    with S() as db:
        u = db.scalar(select(User).where(User.email == email))
        if u is None:
            burn_password_time(password)
            raise AuthFailed()
        t = now()
        if u.locked_until > t:
            raise Locked(u.locked_until - t)
        if not verify_password(password, u.password_hash):
            u.failed_logins += 1
            if u.failed_logins >= MAX_FAILED_LOGINS:
                u.locked_until, u.failed_logins = t + LOCKOUT_SECONDS, 0
            db.commit()
            raise AuthFailed()
        if u.status != "active":
            raise AuthFailed()
        u.failed_logins, u.locked_until, u.last_login_at = 0, 0, t
        db.commit()
        db.refresh(u)
        db.expunge(u)
        return u


def user_public(u: User) -> dict:
    return dict(id=u.id, email=u.email, role=u.role, status=u.status, created_at=u.created_at,
                last_login_at=u.last_login_at)


# ====================================================================== exchange accounts
def account_public(a: ExchangeAccount) -> dict:
    """Everything the browser may know about a stored key. Never the key or the secret."""
    return dict(id=a.id, label=a.label, exchange=a.exchange, region=a.region, env=a.env, key_hint=a.key_hint,
                status=a.status, last_verified_at=a.last_verified_at, last_error=a.last_error or "",
                no_withdraw_attested=bool(a.no_withdraw_attested), created_at=a.created_at)


def clean_account_input(label, region, env, api_key, api_secret) -> tuple:
    label = (label or "").strip()
    if not (1 <= len(label) <= 64):
        raise AccountError("Give the account a short label (1-64 characters).")
    if region not in REGIONS:
        raise AccountError("Region must be india or global.")
    if env not in ENVS:
        raise AccountError("Environment must be testnet or live.")
    api_key, api_secret = (api_key or "").strip(), (api_secret or "").strip()
    if not (8 <= len(api_key) <= 200) or not (8 <= len(api_secret) <= 400):
        raise AccountError("API key and secret look invalid.")
    if re.search(r"\s", api_key + api_secret):
        raise AccountError("API key and secret must not contain spaces.")
    return label, region, env, api_key, api_secret


def verify_exchange(region, env, api_key, api_secret, client_factory=DeltaClient) -> dict:
    """Prove the key works (public + signed call). Returns a safe summary; raises AccountError with a safe message."""
    try:
        client = client_factory(rest_url_for(region, env), api_key, api_secret, timeout=8, max_retries=1)
        client.products()
        balances = client.wallet_balances()
    except Exception as e:                                  # never echo anything that could contain the secret
        msg = str(e)
        for secret in (api_key, api_secret):
            msg = msg.replace(secret, "***")
        hint = ("The exchange rejected these credentials. Check the key/secret, that they were created for this "
                "region and environment, and that your server IP is whitelisted if the exchange requires it.")
        raise AccountError(f"{hint} ({msg[:160]})")
    if not isinstance(balances, list):
        raise AccountError("Unexpected response from the exchange while checking your balance.")
    summary = [dict(asset=b.get("asset_symbol"), balance=float(b.get("balance") or 0),
                    available=float(b.get("available_balance") or 0)) for b in balances if b.get("asset_symbol")]
    return dict(ok=True, balances=summary)


def count_accounts(S, uid) -> int:
    with S() as db:
        return len(list(db.scalars(select(ExchangeAccount.id).where(ExchangeAccount.user_id == uid))))


def public_key_hint(api_key: str) -> str:
    return mask_key(api_key)


# ====================================================================== settings validation
def _num(name, v, lo, hi, as_int=False):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
        raise AccountError(f"{name} must be a number.")
    v = float(v)
    if as_int:
        if v != int(v):
            raise AccountError(f"{name} must be a whole number.")
        v = int(v)
    if not (lo <= v <= hi):
        raise AccountError(f"{name} must be between {lo} and {hi}.")
    return v


def clean_settings_update(s: Settings, body: dict, current: BotSettings) -> dict:
    """Validate a user's settings change against platform limits. Returns only the fields to write."""
    out = {}
    if "symbols" in body:
        syms = body["symbols"]
        if not isinstance(syms, list) or not syms or not all(isinstance(x, str) for x in syms):
            raise AccountError("Choose at least one symbol.")
        syms = list(dict.fromkeys(syms))
        bad = [x for x in syms if x not in s.symbols]
        if bad:
            raise AccountError(f"Unsupported symbol(s): {', '.join(bad)}.")
        out["symbols"] = syms
    if "risk" in body:
        r = body["risk"]
        if not isinstance(r, dict):
            raise AccountError("risk must be an object.")
        unknown = [k for k in r if k not in USER_RISK_FIELDS]
        if unknown:
            raise AccountError(f"These risk settings cannot be changed: {', '.join(unknown)}.")
        merged = {**(current.risk or {})}
        for k, v in r.items():
            lo, hi = s.bounds(k)
            merged[k] = _num(k.replace("_", " "), v, lo, hi, as_int=k in INT_RISK_FIELDS)
        out["risk"] = merged
    if "paper_equity" in body:
        lo, hi = s.bounds("paper_equity")
        out["paper_equity"] = _num("paper equity", body["paper_equity"], lo, hi)
    if "live_capital_cap" in body:
        v = body["live_capital_cap"]
        if v == 0:
            out["live_capital_cap"] = 0.0
        else:
            lo, hi = s.bounds("live_capital_cap")
            out["live_capital_cap"] = _num("live capital cap", v, lo, hi)
    if "telegram_chat_id" in body:
        c = str(body["telegram_chat_id"] or "").strip()
        if c and not _CHAT_ID.match(c):
            raise AccountError("Telegram chat id must be a number.")
        out["telegram_chat_id"] = c
    return out
