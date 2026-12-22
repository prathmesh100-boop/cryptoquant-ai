"""Paper <-> Live switching: server-side readiness checklist and the switch itself.

"Transferring" paper trading to live means promoting the user's CONFIGURATION (strategy is platform-owned; risk
limits, symbols and capital cap are carried over) and, for real money, proving the setup was exercised in paper
first. Open paper positions are never carried across: a simulated fill cannot be turned into a real one at the
same price, so they must be closed first (the wizard can do that for the user).

Every check is evaluated on the server; the browser only displays them.
"""
import logging
import time
from dataclasses import dataclass, field
from typing import Optional

from sqlalchemy import func, select

from .config import USER_RISK_FIELDS, Settings
from .db import BotSettings, EquitySnap, ExchangeAccount, Order, Position, User
from .exchange.delta_client import DeltaClient
from .config import rest_url_for
from .security import Vault, VaultError
from .trader.store import Scope, audit, kv_get, trade_stats

log = logging.getLogger(__name__)
ACTIVE_ORDER_STATES = ("sent", "open", "pending", "partial", "unknown")
LIVE_PHRASE = "ENABLE LIVE TRADING"
PAPER_SCOPE = lambda uid: Scope(uid, "paper", 0)


@dataclass
class Check:
    label: str
    value: str
    ok: bool
    detail: str = ""
    blocking: bool = True


@dataclass
class Report:
    target: str
    checks: list = field(default_factory=list)
    paper: dict = field(default_factory=dict)
    account: Optional[dict] = None

    def add(self, label, value, ok, detail="", blocking=True):
        self.checks.append(Check(label, str(value), bool(ok), detail if not ok else "", blocking))

    @property
    def failures(self):
        return [c.detail or f"{c.label}: {c.value}" for c in self.checks if not c.ok and c.blocking]

    @property
    def warnings(self):
        return [c.detail for c in self.checks if not c.ok and not c.blocking and c.detail]

    @property
    def ready(self):
        return not self.failures

    def as_dict(self):
        return dict(target=self.target, ready=self.ready, failures=self.failures, warnings=self.warnings,
                    checks=[c.__dict__ for c in self.checks], paper=self.paper, account=self.account)


# ====================================================================== paper track record
def paper_report(S, uid: int, now: Optional[float] = None) -> dict:
    now = now or time.time()
    sc = PAPER_SCOPE(uid)
    st = trade_stats(S, sc)
    with S() as db:
        snaps = list(db.execute(select(EquitySnap.ts, EquitySnap.equity).where(
            EquitySnap.user_id == uid, EquitySnap.mode == "paper", EquitySnap.account_id == 0)
            .order_by(EquitySnap.ts)))
        n_open = db.scalar(select(func.count(Position.id)).where(
            Position.user_id == uid, Position.mode == "paper", Position.status == "open")) or 0
    first_ts = snaps[0][0] if snaps else None
    peak, max_dd = 0.0, 0.0
    for _, eq in snaps:
        peak = max(peak, eq)
        if peak > 0:
            max_dd = max(max_dd, 1 - eq / peak)
    return dict(trades=st["trades"], days=round((now - first_ts) / 86400, 2) if first_ts else 0.0,
                win_rate=st["win_rate"], profit_factor=st["profit_factor"], avg_r=st["avg_r"],
                total_pnl=st["total_pnl"], max_drawdown=max_dd, open_positions=n_open)


# ====================================================================== readiness checklist
def _exchange_state(S, vault: Vault, acct: ExchangeAccount, symbols, client_factory):
    """Live look at the user's exchange account: reachable? flat on our symbols? Returns a dict, or raises."""
    key = vault.decrypt(acct.api_key_enc, acct.user_id, "api_key")
    secret = vault.decrypt(acct.api_secret_enc, acct.user_id, "api_secret")
    client = client_factory(rest_url_for(acct.region, acct.env), key, secret, timeout=8, max_retries=1)
    products = {p["symbol"]: p for p in client.products() if p.get("symbol")}
    balances = client.wallet_balances()
    if not isinstance(balances, list):
        raise ValueError("invalid balance response")
    ids = {int(products[x]["id"]): x for x in symbols if x in products}
    positions = [p for p in client.positions() or [] if abs(float(p.get("size") or 0)) > 0
                 and int(p.get("product_id", 0)) in ids]
    orders = [o for o in client.open_orders() or [] if int(o.get("product_id", 0)) in ids]
    settle = next((((products[x].get("settling_asset") or {}).get("symbol")) for x in symbols if x in products), None)
    bal = next((float(b.get("balance") or 0) for b in balances if b.get("asset_symbol") == settle), None)
    return dict(missing=[x for x in symbols if x not in products], positions=positions, orders=orders,
                balance=bal, settle=settle)


def validate_switch(S, s: Settings, vault: Vault, user: User, target: str, account_id: Optional[int] = None,
                    capital_cap: Optional[float] = None, client_factory=DeltaClient,
                    now: Optional[float] = None) -> Report:
    if target not in ("paper", "live"):
        raise ValueError("target must be paper or live")
    rep = Report(target)
    with S() as db:
        bot = db.get(BotSettings, user.id)
        db.expunge(bot)
        acct = None
        wanted = account_id if account_id is not None else bot.live_account_id
        if wanted:
            acct = db.get(ExchangeAccount, int(wanted))
            if acct is not None and acct.user_id != user.id:
                acct = None                                           # never reveal other users' accounts
            if acct is not None:
                db.expunge(acct)
        live_positions = db.scalar(select(func.count(Position.id)).where(
            Position.user_id == user.id, Position.mode == "live", Position.status == "open",
            Position.account_id == (bot.live_account_id or -1))) or 0
        live_orders = list(db.scalars(select(Order).where(
            Order.user_id == user.id, Order.mode == "live", Order.status.in_(ACTIVE_ORDER_STATES),
            Order.account_id == (bot.live_account_id or -1))))
    rep.paper = paper_report(S, user.id, now)

    rep.add("Account", "Active" if user.status == "active" else user.status, user.status == "active",
            "Your account is suspended.")

    if target == "paper":
        rep.add("Open LIVE positions", str(live_positions), live_positions == 0,
                f"Close {live_positions} open LIVE position(s) first (Positions -> Close all), then switch.")
        entry_close = [o for o in live_orders if o.kind not in ("stop", "tp")]
        rep.add("Pending LIVE orders", str(len(entry_close)), not entry_close,
                f"{len(entry_close)} LIVE entry/close order(s) are still unresolved; wait for them to settle.")
        if bot.mode == "live" and acct is not None and live_positions == 0:
            try:
                st = _exchange_state(S, vault, acct, bot.symbols, client_factory)
                rep.add("Exchange positions", str(len(st["positions"])), not st["positions"],
                        "The exchange still shows open position(s) on your trading symbols. They are no longer "
                        "managed once you switch; close them on the exchange first.", blocking=False)
            except Exception:
                rep.add("Exchange check", "Unavailable", False,
                        "Could not verify your exchange account; switching anyway is safe only if you are flat.",
                        blocking=False)
        return rep

    # ----------------------------------------------------------- target == live
    if acct is None:
        rep.add("Exchange account", "Not connected", False,
                "Connect an exchange account first (Accounts page), then come back.")
        return rep
    rep.account = dict(id=acct.id, label=acct.label, env=acct.env, region=acct.region)
    rep.add("Exchange account", f"{acct.label} ({acct.region}/{acct.env})", True)
    rep.add("API key safety", "Trade-only attested" if acct.no_withdraw_attested else "Not attested",
            bool(acct.no_withdraw_attested), "Confirm your API key has trading permission only (no withdrawal).")

    real = acct.env == "live"
    if real:
        halted = kv_get(S, "halt_live", "") == "1"
        rep.add("Real-money trading", "Enabled" if s.allow_real_money and not halted else
                ("Halted by operator" if halted else "Disabled"), s.allow_real_money and not halted,
                "Real-money trading is currently halted by the platform operator." if halted else
                "Real-money trading is not enabled on this platform yet.")

    # risk settings
    try:
        for k in USER_RISK_FIELDS:
            lo, hi = s.bounds(k)
            v = float((bot.risk or {}).get(k))
            if not lo <= v <= hi:
                raise ValueError(k)
        rep.add("Risk settings", "Within platform limits", True)
    except (TypeError, ValueError):
        rep.add("Risk settings", "Invalid", False, "Your risk settings are outside platform limits; review them.")

    # paper track record: required for real money only; informational for testnet
    p, pol = rep.paper, s.promotion
    if real:
        mt, md = int(pol.get("min_trades", 0)), float(pol.get("min_days", 0))
        rep.add("Paper trades", f"{p['trades']} / {mt}", p["trades"] >= mt,
                f"Complete at least {mt} paper trades before risking real money ({p['trades']} so far).")
        rep.add("Paper history", f"{p['days']:.1f} / {md:g} days", p["days"] >= md,
                f"Run paper trading for at least {md:g} days before real money ({p['days']:.1f} so far).")
        mpf = float(pol.get("min_profit_factor", 0) or 0)
        if mpf > 0:
            pf = p["profit_factor"] or 0
            rep.add("Paper profit factor", f"{pf:.2f} / {mpf:g}", pf >= mpf,
                    f"Paper profit factor must be at least {mpf:g}.")
        if pol.get("require_positive_pnl"):
            rep.add("Paper P&L", f"{p['total_pnl']:+.2f}", p["total_pnl"] > 0, "Paper P&L must be positive.")
    else:
        rep.add("Paper history", f"{p['trades']} trades, {p['days']:.1f} days", True, blocking=False)
        rep.add("Environment", "Exchange TESTNET (no real money)", True)

    # capital cap
    cap = float(capital_cap if capital_cap is not None else bot.live_capital_cap or 0)
    lo, hi = s.bounds("live_capital_cap")
    if real:
        rep.add("Capital cap", f"{cap:g}", lo <= cap <= hi,
                f"Set a capital cap between {lo:g} and {hi:g}. The bot sizes trades as if the account held at most "
                f"this amount.")
    elif cap:
        rep.add("Capital cap", f"{cap:g}", lo <= cap <= hi, f"Capital cap must be between {lo:g} and {hi:g}.")

    rep.add("Open paper positions", str(p["open_positions"]), p["open_positions"] == 0,
            f"{p['open_positions']} paper position(s) are open. Tick 'close paper positions' to close them "
            f"automatically, or let them finish.")

    # the live exchange account
    try:
        st = _exchange_state(S, vault, acct, bot.symbols, client_factory)
    except VaultError:
        rep.add("Exchange connection", "Credentials unreadable", False,
                "Stored credentials cannot be decrypted. Delete and re-add this exchange account.")
        return rep
    except Exception:
        rep.add("Exchange connection", "Check failed", False,
                "Could not reach the exchange or the key was rejected. Verify the account on the Accounts page.")
        return rep
    rep.add("Exchange connection", "Healthy", True)
    rep.add("Symbols on exchange", "All listed" if not st["missing"] else ", ".join(st["missing"]),
            not st["missing"], f"These symbols are not listed on {acct.region}/{acct.env}: "
                               f"{', '.join(st['missing'])}. Remove them in Settings.")
    rep.add("Exchange positions", str(len(st["positions"])), not st["positions"],
            f"The exchange account has {len(st['positions'])} open position(s) on your symbols. "
            f"Close them first so the bot starts from a flat account.")
    rep.add("Exchange orders", str(len(st["orders"])), not st["orders"],
            f"The exchange account has {len(st['orders'])} open order(s) on your symbols. Cancel them first.")
    if st["balance"] is not None:
        rep.add("Wallet balance", f"{st['balance']:.2f} {st['settle'] or ''}".strip(), st["balance"] > 0,
                "The wallet balance is zero; fund the account first.", blocking=real)
    return rep


# ====================================================================== the switch itself
def apply_switch(S, user: User, rep: Report, target: str, account_id: Optional[int], capital_cap: Optional[float],
                 ip: Optional[str] = None) -> dict:
    """Write the new mode. The supervisor notices the change and swaps the user's broker (a hot restart)."""
    t = int(time.time())
    with S() as db:
        b = db.get(BotSettings, user.id)
        before = dict(mode=b.mode, account=b.live_account_id)
        b.mode = target
        if target == "live":
            b.live_account_id = int(account_id if account_id is not None else b.live_account_id)
            if capital_cap is not None:
                b.live_capital_cap = float(capital_cap)
            b.promoted_at = t
        b.version += 1
        b.updated_at = t
        db.commit()
        after = dict(mode=b.mode, account=b.live_account_id, cap=b.live_capital_cap, version=b.version)
    audit(S, f"mode.{target}", user_id=user.id, actor_id=user.id, ip=ip, detail=dict(
        before=before, after=after, paper=rep.paper, account=rep.account, warnings=rep.warnings))
    return after
