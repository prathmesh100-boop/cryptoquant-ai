"""Multi-tenant dashboard API + static frontend.

Every route that touches customer data resolves the user from the JWT and filters by that id. Nothing in a
request body or URL can select another user's data. Exchange secrets are never returned.
"""
import asyncio
import hmac
import json
import logging
import time
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import select, update

from . import accounts as acc
from . import modes
from .config import Settings, rest_url_for, ws_url_for
from .db import (AuditLog, BotSettings, Command, EquitySnap, ExchangeAccount, Order, Position, SignalLog, Trade,
                 User)
from .exchange.delta_client import DeltaClient
from .security import (check_password_policy, RateLimiter, Vault, decode_token, hash_password, issue_token, mask_key, verify_password)
from .trader import store
from .trader.store import Scope, skey

log = logging.getLogger(__name__)
ACTIVE_ORDER_STATES = ("sent", "open", "pending", "partial", "unknown")
HEARTBEAT_FRESH = 90


# ---------------------------------------------------------------- request bodies
class RegisterBody(BaseModel):
    email: str
    password: str
    accept_terms: bool = False


class LoginBody(BaseModel):
    email: str
    password: str


class PasswordBody(BaseModel):
    current_password: str
    new_password: str


class AccountBody(BaseModel):
    label: str
    region: str
    env: str
    api_key: str
    api_secret: str
    no_withdraw_attested: bool = False
    password: str


class SettingsBody(BaseModel):
    symbols: Optional[list] = None
    risk: Optional[dict] = None
    paper_equity: Optional[float] = None
    live_capital_cap: Optional[float] = None
    telegram_chat_id: Optional[str] = None


class ModeBody(BaseModel):
    mode: str
    confirm: bool = False
    phrase: str = ""
    password: str = ""
    ack_risk: bool = False
    account_id: Optional[int] = None
    live_capital_cap: Optional[float] = None
    close_paper_positions: bool = False


class ConfirmBody(BaseModel):
    confirm: bool = False


class CloseAllBody(BaseModel):
    confirmation: str = ""


class StatusBody(BaseModel):
    status: str


class HaltBody(BaseModel):
    halt: bool


def create_app(S, s: Settings, vault: Optional[Vault] = None, client_factory=DeltaClient) -> FastAPI:
    vault = vault or Vault(s.master_key)
    app = FastAPI(title="CryptoQuant", docs_url=None, redoc_url=None, openapi_url=None)
    login_ip = RateLimiter(20, 300)
    register_ip = RateLimiter(10, 3600)
    sensitive_user = RateLimiter(10, 600)          # password re-auth attempts per user

    if s.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=s.cors_origins, allow_credentials=False,
                           allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Authorization", "Content-Type"])

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("Cache-Control", "no-store" if request.url.path.startswith("/api") else "no-cache")
        resp.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; connect-src 'self' https: wss:; img-src 'self' data:; "
                                "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        return resp

    def client_ip(request: Request) -> str:
        if s.trust_proxy:
            fwd = request.headers.get("x-forwarded-for", "")
            if fwd:
                return fwd.split(",")[0].strip()
        return request.client.host if request.client else "?"

    # ---------------------------------------------------------------- auth dependency
    def user_from_token(token: str) -> Optional[User]:
        c = decode_token(s.jwt_secret, token)
        if not c:
            return None
        with S() as db:
            u = db.get(User, c["uid"])
            if u is None or u.token_version != c["tv"] or u.status != "active":
                return None
            db.expunge(u)
            return u

    def current_user(authorization: str = Header(default="")) -> User:
        u = user_from_token(authorization.removeprefix("Bearer ").strip())
        if u is None:
            raise HTTPException(401, "invalid or expired session")
        return u

    def admin_user(u: User = Depends(current_user)) -> User:
        if u.role != "admin":
            raise HTTPException(403, "admin only")
        return u

    def reauth(u: User, password: str):
        if not sensitive_user.allow(f"u{u.id}"):
            raise HTTPException(429, "Too many password attempts. Try again later.")
        with S() as db:
            row = db.get(User, u.id)
            ok = bool(password) and verify_password(password, row.password_hash)
        if not ok:
            raise HTTPException(403, "Password is incorrect.")

    # ---------------------------------------------------------------- per-user helpers
    def load_bot(uid) -> BotSettings:
        with S() as db:
            b = db.get(BotSettings, uid)
            if b is None:
                raise HTTPException(404, "bot settings missing")
            db.expunge(b)
            return b

    def scope_of(b: BotSettings) -> Scope:
        if b.mode == "live" and b.live_account_id:
            return Scope(b.user_id, "live", b.live_account_id)
        return Scope(b.user_id, "paper", 0)

    def get_account(uid, account_id) -> ExchangeAccount:
        with S() as db:
            a = db.get(ExchangeAccount, account_id)
            if a is None or a.user_id != uid:
                raise HTTPException(404, "exchange account not found")
            db.expunge(a)
            return a

    def engine_status(uid) -> dict:
        hb = int(store.ukv_get(S, uid, "heartbeat", "0") or 0)
        age = max(0, int(time.time()) - hb) if hb else None
        stored = store.ukv_get(S, uid, "engine_status", "") or ""
        if age is not None and age <= HEARTBEAT_FRESH:
            st = stored if stored in ("starting", "running", "connection_lost", "reconnecting") else "running"
        elif stored == "error":
            st = "error"
        else:
            st = "offline"
        return dict(status=st, heartbeat_age=age, last_heartbeat=hb or None,
                    error=store.ukv_get(S, uid, "engine_stop_error", "") or "")

    def status_for(u: User) -> dict:
        b = load_bot(u.id)
        sc = scope_of(b)
        eng = engine_status(u.id)
        blob = store.ujget(S, u.id, skey("status", sc), {}) or {}
        acct = None
        if sc.mode == "live":
            with S() as db:
                a = db.get(ExchangeAccount, sc.acct)
                acct = dict(id=a.id, label=a.label, env=a.env, region=a.region) if a else None
        env = acct["env"] if acct else "paper"
        label = "PAPER" if sc.mode == "paper" else ("LIVE" if env == "live" else "TESTNET")
        region = acct["region"] if acct else s.data_region
        fenv = acct["env"] if acct else s.data_env
        feed_urls = dict(ws=ws_url_for(region, fenv), rest=rest_url_for(region, fenv))
        return dict(mode=sc.mode, env=env, label=label, account=acct,
                    state=store.ukv_get(S, u.id, skey("state", sc), "offline"),
                    halt_reason=store.ukv_get(S, u.id, skey("halt_reason", sc), ""),
                    heartbeat_age=eng["heartbeat_age"], last_heartbeat=eng["last_heartbeat"],
                    engine_status=eng["status"], engine_error=eng["error"],
                    open_positions=len(store.open_positions(S, sc)), symbols=b.symbols,
                    timeframe=s.trade_timeframe, feed_urls=feed_urls,
                    platform_halt=(store.kv_get(S, "halt_live", "") == "1"), **blob)

    def positions_for(b: BotSettings):
        sc = scope_of(b)
        prices = (store.ujget(S, b.user_id, skey("status", sc), {}) or {}).get("prices", {})
        out = []
        for p in store.open_positions(S, sc):
            d = store.row_dict(p)
            px = prices.get(p.symbol)
            d["mark"] = px
            d["unrealized"] = (1 if p.side == "LONG" else -1) * (px - p.entry) * p.units if px else None
            out.append(d)
        return out

    def enqueue(uid, kind, payload=None) -> int:
        with S() as db:
            c = Command(user_id=uid, kind=kind, payload=payload or {}, status="pending", created_at=int(time.time()))
            db.add(c)
            db.commit()
            return c.id

    def command_view(uid, cid):
        with S() as db:
            c = db.get(Command, cid)
            if c is None or c.user_id != uid:
                raise HTTPException(404, "command not found")
            return dict(id=c.id, kind=c.kind, status=c.status, result=c.result or {})

    def run_command(uid, kind, payload=None, wait=20.0):
        """Queue a command for the user's bot and wait briefly for its result."""
        if engine_status(uid)["status"] in ("offline", "error"):
            raise HTTPException(409, "Your trading engine is not running right now. It starts automatically; "
                                     "check the engine status and try again in a moment.")
        cid = enqueue(uid, kind, payload)
        deadline = time.time() + wait
        while time.time() < deadline:
            v = command_view(uid, cid)
            if v["status"] in ("done", "failed", "expired"):
                if v["status"] == "failed":
                    raise HTTPException(502, v["result"].get("message", "command failed"))
                if v["status"] == "expired":
                    raise HTTPException(504, v["result"].get("message", "command expired"))
                return {**v["result"], "command_id": cid}
            time.sleep(0.25)
        return {"status": "queued", "command_id": cid,
                "message": "The bot has not confirmed yet; check Positions shortly."}

    api = APIRouter(prefix="/api")

    # ================================================================ auth
    @api.get("/health")
    def health():
        return {"ok": True}

    @api.post("/auth/register")
    def register(body: RegisterBody, request: Request):
        if not s.allow_registration:
            raise HTTPException(403, "Registration is closed.")
        if not register_ip.allow(client_ip(request)):
            raise HTTPException(429, "Too many sign-ups from this address. Try again later.")
        try:
            u = acc.create_user(S, s, body.email, body.password, accept_terms=body.accept_terms)
        except acc.AccountError as e:
            raise HTTPException(400, str(e))
        store.audit(S, "auth.register", user_id=u.id, actor_id=u.id, ip=client_ip(request))
        return {"token": issue_token(s.jwt_secret, u.id, u.token_version, s.token_ttl_minutes),
                "user": acc.user_public(u)}

    @api.post("/auth/login")
    def login(body: LoginBody, request: Request):
        ip = client_ip(request)
        if not login_ip.allow(ip):
            raise HTTPException(429, "Too many attempts. Try again in a few minutes.")
        try:
            u = acc.authenticate(S, body.email, body.password)
        except acc.Locked as e:
            raise HTTPException(429, f"Account temporarily locked. Try again in {max(1, e.seconds // 60)} min.")
        except acc.AuthFailed:
            raise HTTPException(401, "Invalid email or password.")
        store.audit(S, "auth.login", user_id=u.id, actor_id=u.id, ip=ip)
        return {"token": issue_token(s.jwt_secret, u.id, u.token_version, s.token_ttl_minutes),
                "user": acc.user_public(u)}

    @api.get("/auth/me")
    def me(u: User = Depends(current_user)):
        return {**acc.user_public(u), "registration_open": s.allow_registration}

    def bump_sessions(uid) -> int:
        with S() as db:
            row = db.get(User, uid)
            row.token_version += 1
            db.commit()
            return row.token_version

    @api.post("/auth/logout-all")
    def logout_all(request: Request, u: User = Depends(current_user)):
        bump_sessions(u.id)
        store.audit(S, "auth.logout_all", user_id=u.id, actor_id=u.id, ip=client_ip(request))
        return {"ok": True}

    @api.post("/auth/change-password")
    def change_password(body: PasswordBody, request: Request, u: User = Depends(current_user)):
        reauth(u, body.current_password)
        problem = check_password_policy(body.new_password, u.email)
        if problem:
            raise HTTPException(400, problem)
        with S() as db:
            row = db.get(User, u.id)
            row.password_hash = hash_password(body.new_password)
            row.token_version += 1
            db.commit()
            tv = row.token_version
        store.audit(S, "auth.change_password", user_id=u.id, actor_id=u.id, ip=client_ip(request))
        return {"token": issue_token(s.jwt_secret, u.id, tv, s.token_ttl_minutes)}

    # ================================================================ exchange accounts
    @api.get("/exchange/accounts")
    def list_accounts(u: User = Depends(current_user)):
        with S() as db:
            rows = list(db.scalars(select(ExchangeAccount).where(ExchangeAccount.user_id == u.id)
                                   .order_by(ExchangeAccount.id)))
        return {"accounts": [acc.account_public(a) for a in rows], "egress_ip": s.platform_egress_ip,
                "max_accounts": acc.MAX_ACCOUNTS_PER_USER}

    @api.post("/exchange/accounts")
    def add_account(body: AccountBody, request: Request, u: User = Depends(current_user)):
        reauth(u, body.password)
        if not body.no_withdraw_attested:
            raise HTTPException(400, "Confirm that the API key has trading permission only (no withdrawals).")
        try:
            label, region, env, key, secret = acc.clean_account_input(body.label, body.region, body.env,
                                                                      body.api_key, body.api_secret)
            if acc.count_accounts(S, u.id) >= acc.MAX_ACCOUNTS_PER_USER:
                raise acc.AccountError(f"You can connect at most {acc.MAX_ACCOUNTS_PER_USER} exchange accounts.")
            result = acc.verify_exchange(region, env, key, secret, client_factory)
        except acc.AccountError as e:
            raise HTTPException(400, str(e))
        t = int(time.time())
        with S() as db:
            if db.scalar(select(ExchangeAccount.id).where(ExchangeAccount.user_id == u.id,
                                                          ExchangeAccount.label == label)):
                raise HTTPException(400, "You already have an account with that label.")
            a = ExchangeAccount(user_id=u.id, label=label, region=region, env=env, key_hint=mask_key(key),
                                api_key_enc=vault.encrypt(key, u.id, "api_key"),
                                api_secret_enc=vault.encrypt(secret, u.id, "api_secret"),
                                status="verified", last_verified_at=t, last_error="",
                                no_withdraw_attested=True, created_at=t, updated_at=t)
            db.add(a)
            db.commit()
            db.refresh(a)
            out = acc.account_public(a)
        store.audit(S, "exchange.add", user_id=u.id, actor_id=u.id, ip=client_ip(request),
                    detail=dict(account=a.id, region=region, env=env))
        return {"account": out, "balances": result["balances"]}

    @api.post("/exchange/accounts/{account_id}/verify")
    def verify_account(account_id: int, u: User = Depends(current_user)):
        a = get_account(u.id, account_id)
        try:
            result = acc.verify_exchange(a.region, a.env, vault.decrypt(a.api_key_enc, u.id, "api_key"),
                                         vault.decrypt(a.api_secret_enc, u.id, "api_secret"), client_factory)
            status, err = "verified", ""
        except acc.AccountError as e:
            status, err, result = "failed", str(e), {"balances": []}
        except Exception:
            status, err, result = "failed", "Stored credentials could not be used; re-add this account.", {"balances": []}
        with S() as db:
            db.execute(update(ExchangeAccount).where(ExchangeAccount.id == a.id, ExchangeAccount.user_id == u.id)
                       .values(status=status, last_error=err, last_verified_at=int(time.time())))
            db.commit()
        return {"status": status, "error": err, "balances": result["balances"]}

    @api.delete("/exchange/accounts/{account_id}")
    def delete_account(account_id: int, request: Request,
                       password: str = Header(default="", alias="X-Confirm-Password"),
                       u: User = Depends(current_user)):
        reauth(u, password)
        a = get_account(u.id, account_id)
        b = load_bot(u.id)
        if b.live_account_id == a.id and b.mode == "live":
            raise HTTPException(409, "This account is in use for LIVE trading. Switch to paper first.")
        with S() as db:
            open_n = len(list(db.scalars(select(Position.id).where(
                Position.user_id == u.id, Position.account_id == a.id, Position.status == "open"))))
            if open_n:
                raise HTTPException(409, f"{open_n} tracked position(s) remain on this account; close them first.")
            db.execute(update(BotSettings).where(BotSettings.user_id == u.id, BotSettings.live_account_id == a.id)
                       .values(live_account_id=None, version=BotSettings.version + 1))
            db.delete(db.get(ExchangeAccount, a.id))
            db.commit()
        store.audit(S, "exchange.delete", user_id=u.id, actor_id=u.id, ip=client_ip(request),
                    detail=dict(account=a.id))
        return {"deleted": True}

    # ================================================================ settings
    def settings_view(b: BotSettings) -> dict:
        return dict(mode=b.mode, live_account_id=b.live_account_id, symbols=b.symbols, risk=b.risk,
                    paper_equity=b.paper_equity, live_capital_cap=b.live_capital_cap,
                    telegram_chat_id=b.telegram_chat_id, version=b.version, promoted_at=b.promoted_at,
                    symbol_universe=s.symbols, limits=s.limits, strategy=s.strategy,
                    timeframe=s.trade_timeframe, promotion=s.promotion,
                    platform=dict(allow_real_money=s.allow_real_money,
                                  telegram_enabled=bool(s.telegram_token)))

    @api.get("/settings")
    def get_settings(u: User = Depends(current_user)):
        return settings_view(load_bot(u.id))

    @api.put("/settings")
    def put_settings(body: SettingsBody, request: Request, u: User = Depends(current_user)):
        b = load_bot(u.id)
        try:
            changes = acc.clean_settings_update(s, body.model_dump(exclude_none=True), b)
        except acc.AccountError as e:
            raise HTTPException(400, str(e))
        sc = scope_of(b)
        if "symbols" in changes:
            held = {p.symbol for p in store.open_positions(S, sc)}
            dropped = held - set(changes["symbols"])
            if dropped:
                raise HTTPException(409, f"Close your open {', '.join(sorted(dropped))} position(s) before removing "
                                         f"the symbol.")
        if "paper_equity" in changes and changes["paper_equity"] != b.paper_equity:
            ps = Scope(u.id, "paper", 0)
            if store.trade_stats(S, ps)["trades"] or store.open_positions(S, ps):
                raise HTTPException(409, "The paper balance is locked once paper trading has started, so your "
                                         "track record stays honest.")
        if "live_capital_cap" in changes and changes["live_capital_cap"] == 0 and b.mode == "live":
            a = get_account(u.id, b.live_account_id) if b.live_account_id else None
            if a and a.env == "live":
                raise HTTPException(400, "Real-money trading needs a capital cap greater than zero.")
        t = int(time.time())
        with S() as db:
            row = db.get(BotSettings, u.id)
            for k, v in changes.items():
                setattr(row, k, v)
            row.version += 1
            row.updated_at = t
            db.commit()
            db.expunge(row)
        store.audit(S, "settings.update", user_id=u.id, actor_id=u.id, ip=client_ip(request),
                    detail={k: v for k, v in changes.items() if k != "telegram_chat_id"})
        return settings_view(row)

    # ================================================================ mode switching (the gear)
    @api.get("/mode")
    def current_mode(u: User = Depends(current_user)):
        st = status_for(u)
        return {"mode": st["mode"], "label": st["label"]}

    @api.get("/mode/validation")
    def mode_validation(target: str = "live", account_id: Optional[int] = None,
                        live_capital_cap: Optional[float] = None, u: User = Depends(current_user)):
        if target not in ("paper", "live"):
            raise HTTPException(400, "mode must be paper or live")
        rep = modes.validate_switch(S, s, vault, u, target, account_id, live_capital_cap, client_factory)
        return {"mode": load_bot(u.id).mode, **rep.as_dict()}

    @api.post("/mode")
    def switch_mode(body: ModeBody, request: Request, u: User = Depends(current_user)):
        if body.mode not in ("paper", "live"):
            raise HTTPException(400, "mode must be paper or live")
        if not body.confirm:
            raise HTTPException(400, "mode change requires confirm=true")
        b = load_bot(u.id)
        if body.mode == b.mode and (body.mode == "paper" or body.account_id in (None, b.live_account_id)):
            return {"mode": b.mode, "changed": False}
        if body.mode == "live":
            if not hmac.compare_digest(body.phrase, modes.LIVE_PHRASE):
                raise HTTPException(400, f'Type exactly "{modes.LIVE_PHRASE}" to enable LIVE trading.')
            reauth(u, body.password)
        rep = modes.validate_switch(S, s, vault, u, body.mode, body.account_id, body.live_capital_cap, client_factory)
        if body.mode == "live":
            if rep.account and rep.account["env"] == "live" and not body.ack_risk:
                raise HTTPException(400, "Acknowledge that you are risking real money and can lose it.")
            if body.close_paper_positions and rep.paper["open_positions"]:
                run_command(u.id, "close_all", wait=30)           # simulated, so safe to do on the user's behalf
                rep = modes.validate_switch(S, s, vault, u, "live", body.account_id, body.live_capital_cap,
                                            client_factory)
        if not rep.ready:
            raise HTTPException(409, detail={"message": "Mode change blocked", "failures": rep.failures})
        after = modes.apply_switch(S, u, rep, body.mode, body.account_id, body.live_capital_cap,
                                   ip=client_ip(request))
        log.warning("user %s switched trading mode %s -> %s", u.id, b.mode, body.mode)
        return {"mode": body.mode, "changed": True, "starts_paused": body.mode == "live", **after}

    @api.get("/mode/history")
    def mode_history(u: User = Depends(current_user)):
        with S() as db:
            rows = list(db.scalars(select(AuditLog).where(AuditLog.user_id == u.id, AuditLog.action.like("mode.%"))
                                   .order_by(AuditLog.id.desc()).limit(20)))
        return [dict(ts=r.ts, action=r.action, detail=r.detail) for r in rows]

    # ================================================================ trading data (always the caller's own)
    @api.get("/status")
    def status(u: User = Depends(current_user)):
        return status_for(u)

    @api.get("/engine")
    def engine(u: User = Depends(current_user)):
        return engine_status(u.id)

    @api.get("/positions")
    def positions(u: User = Depends(current_user)):
        return positions_for(load_bot(u.id))

    @api.get("/orders")
    def orders(u: User = Depends(current_user)):
        sc = scope_of(load_bot(u.id))
        with S() as db:
            rows = list(db.scalars(select(Order).where(
                Order.user_id == u.id, Order.mode == sc.mode, Order.account_id == sc.acct,
                Order.status.in_(ACTIVE_ORDER_STATES)).order_by(Order.id.desc())))
        return [store.row_dict(r) for r in rows]

    @api.get("/trades")
    def trades(limit: int = 100, u: User = Depends(current_user)):
        return store.recent(S, Trade, scope_of(load_bot(u.id)), min(limit, 500))

    @api.get("/signals")
    def signals(limit: int = 50, u: User = Depends(current_user)):
        return store.recent(S, SignalLog, scope_of(load_bot(u.id)), min(limit, 200))

    @api.get("/events")
    def events(limit: int = 100, u: User = Depends(current_user)):
        return store.recent_events(S, u.id, min(limit, 300))

    @api.get("/equity")
    def equity(hours: int = 168, u: User = Depends(current_user)):
        sc = scope_of(load_bot(u.id))
        since = int(time.time()) - min(hours, 24 * 90) * 3600
        with S() as db:
            rows = list(db.execute(select(EquitySnap.ts, EquitySnap.equity).where(
                EquitySnap.user_id == u.id, EquitySnap.mode == sc.mode, EquitySnap.account_id == sc.acct,
                EquitySnap.ts >= since).order_by(EquitySnap.ts)))
        stride = max(1, len(rows) // 1000)
        return [dict(ts=r[0], equity=r[1]) for r in rows[::stride]]

    @api.get("/stats")
    def stats(u: User = Depends(current_user)):
        return store.trade_stats(S, scope_of(load_bot(u.id)))

    @api.get("/config")
    def config(u: User = Depends(current_user)):
        b, st = load_bot(u.id), None
        v = settings_view(b)
        st = status_for(u)
        return dict(mode=st["mode"], env=st["env"], symbols=b.symbols, timeframe=s.trade_timeframe, risk=b.risk,
                    strategy=s.strategy, live_capital_cap=b.live_capital_cap, **{"limits": v["limits"]})

    # ---------------- control (all go through the user's bot via the mailbox) ----------------
    @api.post("/bot/{action}")
    def control(action: str, body: ConfirmBody = ConfirmBody(), u: User = Depends(current_user)):
        if action not in ("pause", "resume", "kill"):
            raise HTTPException(404, "unknown action")
        if action == "kill" and not body.confirm:
            raise HTTPException(400, "kill requires confirm=true")
        if action == "resume" and store.kv_get(S, "halt_live", "") == "1" and load_bot(u.id).mode == "live":
            raise HTTPException(409, "Live trading is halted platform-wide by the operator.")
        if action == "kill":                                  # a kill must be accepted even if the bot looks down
            cid = enqueue(u.id, "kill")
        else:
            cid = enqueue(u.id, action)
        store.log_event(S, u.id, "warn", "command", f"{action} requested via dashboard")
        return dict(queued=action, command_id=cid)

    @api.get("/commands/{command_id}")
    def command_status(command_id: int, u: User = Depends(current_user)):
        return command_view(u.id, command_id)

    @api.post("/positions/{position_id}/close")
    def close_position(position_id: int, body: ConfirmBody, u: User = Depends(current_user)):
        if not body.confirm:
            raise HTTPException(400, "position close requires explicit confirmation")
        return run_command(u.id, "close_position", {"position_id": position_id})

    @api.post("/positions/close-all")
    def close_all(body: CloseAllBody, u: User = Depends(current_user)):
        if body.confirmation != "CLOSE ALL":
            raise HTTPException(400, 'type exactly "CLOSE ALL" to confirm closing every position')
        return run_command(u.id, "close_all", wait=45)

    @api.post("/orders/{order_id}/cancel")
    def cancel_order(order_id: int, body: ConfirmBody, u: User = Depends(current_user)):
        if not body.confirm:
            raise HTTPException(400, "order cancellation requires explicit confirmation")
        return run_command(u.id, "cancel_order", {"order_id": order_id})

    # ================================================================ admin
    @api.get("/admin/overview")
    def admin_overview(_: User = Depends(admin_user)):
        with S() as db:
            users = list(db.scalars(select(User)))
            bots = list(db.scalars(select(BotSettings)))
        now = int(time.time())
        workers = []
        with S() as db:
            from .db import KV
            for r in db.scalars(select(KV).where(KV.key.like("worker:%"))):
                try:
                    d = json.loads(r.value)
                except ValueError:
                    continue
                workers.append(dict(id=r.key[7:], **d, alive=now - d.get("ts", 0) < 30))
        return dict(users=len(users), active=sum(1 for x in users if x.status == "active"),
                    live_bots=sum(1 for x in bots if x.mode == "live"), paper_bots=sum(1 for x in bots if x.mode == "paper"),
                    halt_live=store.kv_get(S, "halt_live", "") == "1", allow_real_money=s.allow_real_money,
                    workers=workers)

    @api.get("/admin/users")
    def admin_users(_: User = Depends(admin_user)):
        with S() as db:
            rows = list(db.execute(select(User, BotSettings).join(BotSettings, BotSettings.user_id == User.id)
                                   .order_by(User.id)))
        return [dict(**acc.user_public(u), mode=b.mode, engine=engine_status(u.id)["status"],
                     lease_owner=b.lease_owner) for u, b in rows]

    @api.post("/admin/users/{user_id}/status")
    def admin_set_status(user_id: int, body: StatusBody, request: Request, a: User = Depends(admin_user)):
        if body.status not in ("active", "suspended"):
            raise HTTPException(400, "status must be active or suspended")
        if user_id == a.id:
            raise HTTPException(400, "You cannot change your own status.")
        with S() as db:
            row = db.get(User, user_id)
            if row is None:
                raise HTTPException(404, "user not found")
            row.status = body.status
            if body.status == "suspended":
                row.token_version += 1                         # kick every session
            db.commit()
        store.audit(S, f"admin.{body.status}", user_id=user_id, actor_id=a.id, ip=client_ip(request))
        return {"id": user_id, "status": body.status}

    @api.post("/admin/halt-live")
    def admin_halt_live(body: HaltBody, request: Request, a: User = Depends(admin_user)):
        store.kv_set(S, "halt_live", "1" if body.halt else "0")
        store.audit(S, "admin.halt_live", actor_id=a.id, ip=client_ip(request), detail=dict(halt=body.halt))
        return {"halt_live": body.halt}

    @api.get("/admin/audit")
    def admin_audit(limit: int = 100, _: User = Depends(admin_user)):
        with S() as db:
            rows = list(db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(min(limit, 500))))
        return [dict(ts=r.ts, user_id=r.user_id, actor_id=r.actor_id, action=r.action, ip=r.ip) for r in rows]

    # ================================================================ push channel
    def snapshot_topics(u: User) -> dict:
        b = load_bot(u.id)
        sc = scope_of(b)
        return {"status": status_for(u), "positions": positions_for(b),
                "trades": store.recent(S, Trade, sc, 300), "signals": store.recent(S, SignalLog, sc, 100),
                "events": store.recent_events(S, u.id, 150), "stats": store.trade_stats(S, sc)}

    @app.websocket("/api/ws")
    async def ws_endpoint(websocket: WebSocket):
        await websocket.accept()
        try:
            first = await asyncio.wait_for(websocket.receive_json(), timeout=10)
            user = user_from_token(str(first.get("token", ""))) if isinstance(first, dict) and \
                first.get("type") == "auth" else None
            if user is None:
                await websocket.close(code=4401)
                return
        except Exception:
            try:
                await websocket.close(code=4401)
            except Exception:
                pass
            return
        await websocket.send_json({"topic": "hello", "data": {"ok": True}})
        last: dict = {}
        try:
            while True:
                fresh = await asyncio.to_thread(user_from_token, str(first.get("token", "")))
                if fresh is None:                               # logged out / suspended: drop the socket
                    await websocket.close(code=4401)
                    return
                snap = await asyncio.to_thread(snapshot_topics, fresh)
                for topic, data in snap.items():
                    blob = json.dumps(data, sort_keys=True, default=str)
                    if last.get(topic) != blob:
                        last[topic] = blob
                        await websocket.send_json({"topic": topic, "data": json.loads(blob)})
                try:
                    await asyncio.wait_for(websocket.receive_text(), timeout=2.5)
                except asyncio.TimeoutError:
                    pass
        except (WebSocketDisconnect, RuntimeError):
            return

    app.include_router(api)
    ui = Path(__file__).resolve().parent.parent / "dashboard"
    if ui.exists():
        app.mount("/", StaticFiles(directory=str(ui), html=True), name="ui")
    return app
