import { useCallback, useEffect, useMemo, useState } from "react";
import { useDashboard } from "../hooks/dashboard";
import { api, ExchangeAccount, ModeValidation, UserSettings } from "../lib/api";
import { num, pct } from "../lib/format";

export const LIVE_PHRASE = "ENABLE LIVE TRADING";
interface Props { open: boolean; onClose: () => void; onNavigate?: (page: string) => void }
type Step = "pick" | "report" | "setup" | "confirm";

const Check = ({ ok, blocking }: { ok: boolean; blocking: boolean }) =>
  <span className={ok ? "text-emerald-500" : blocking ? "text-red-500" : "text-amber-500"}>{ok ? "✓" : blocking ? "✕" : "!"}</span>;

export function TradingModeSettings({ open, onClose, onNavigate }: Props) {
  const { status, refresh } = useDashboard();
  const current = status?.mode ?? "paper";
  const [step, setStep] = useState<Step>("pick");
  const [target, setTarget] = useState<"paper" | "live" | null>(null);
  const [accounts, setAccounts] = useState<ExchangeAccount[]>([]);
  const [settings, setSettings] = useState<UserSettings | null>(null);
  const [accountId, setAccountId] = useState<number | null>(null);
  const [cap, setCap] = useState("");
  const [closePaper, setClosePaper] = useState(false);
  const [val, setVal] = useState<ModeValidation | null>(null);
  const [password, setPassword] = useState("");
  const [phrase, setPhrase] = useState("");
  const [ack, setAck] = useState(false);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");

  const reset = () => { setStep("pick"); setTarget(null); setVal(null); setPassword(""); setPhrase(""); setAck(false); setError(""); };

  useEffect(() => {
    if (!open) { reset(); setDone(""); return; }
    let alive = true;
    Promise.all([api.accounts(), api.settings()]).then(([a, s]) => {
      if (!alive) return;
      setAccounts(a.accounts); setSettings(s);
      setAccountId(s.live_account_id ?? a.accounts[0]?.id ?? null);
      setCap(s.live_capital_cap ? String(s.live_capital_cap) : "");
    }).catch((e) => alive && setError((e as Error).message));
    return () => { alive = false; };
  }, [open]);

  const account = useMemo(() => accounts.find((a) => a.id === accountId) ?? null, [accounts, accountId]);
  const real = account?.env === "live";

  const validate = useCallback(async (t: "paper" | "live", acct = accountId, c = cap) => {
    setLoading(true); setError("");
    try { setVal(await api.modeValidation(t, acct ?? undefined, c ? Number(c) : undefined)); }
    catch (e) { setError((e as Error).message); }
    finally { setLoading(false); }
  }, [accountId, cap]);

  if (!open) return null;

  const choose = async (t: "paper" | "live") => {
    setDone(""); setTarget(t); setVal(null); setError("");
    setStep(t === "live" ? "report" : "confirm");
    await validate(t);
  };

  const submit = async () => {
    if (!target) return;
    setSaving(true); setError("");
    try {
      const r = await api.switchMode(target === "live"
        ? { mode: "live", phrase, password, ack_risk: ack, account_id: accountId ?? undefined,
            live_capital_cap: cap ? Number(cap) : undefined, close_paper_positions: closePaper }
        : { mode: "paper" });
      await refresh();
      setDone(target === "live"
        ? "LIVE mode is on. Your bot starts PAUSED: review the dashboard, then press Resume when you are ready to trade."
        : "Back in PAPER mode.");
      reset();
      void r;
    } catch (e) { setError((e as Error).message); }
    finally { setSaving(false); }
  };

  const p = val?.paper;
  const livePhraseOk = phrase === LIVE_PHRASE;
  const canGoLive = !!val?.ready && livePhraseOk && password.length > 0 && (!real || ack) && !saving;
  const pol = settings?.promotion;

  return <div className="fixed inset-0 z-[100] flex items-center justify-center overflow-y-auto bg-black/75 p-3 sm:p-6" role="presentation"
    onMouseDown={(e) => { if (e.target === e.currentTarget && !saving) onClose(); }}>
    <section className="panel my-auto max-h-[calc(100dvh-24px)] w-full max-w-xl overflow-y-auto p-5 shadow-2xl sm:p-6" role="dialog" aria-modal="true" aria-labelledby="settings-title">
      <header className="flex items-start justify-between gap-4 border-b border-slate-200 pb-4 dark:border-ink-600/60">
        <div><p className="panel-title">Settings</p><h2 id="settings-title" className="mt-1 text-xl font-semibold">Trading Mode</h2></div>
        <button className="btn !px-2" onClick={onClose} aria-label="Close settings">✕</button>
      </header>

      <div className="mt-5 rounded-xl border border-sky-500/40 bg-sky-500/5 p-4">
        <div className="text-xs font-semibold uppercase tracking-wider text-slate-500">Currently active</div>
        <div className={`mt-1 text-2xl font-bold tracking-wide ${status?.label === "LIVE" ? "text-red-500" : status?.label === "TESTNET" ? "text-amber-500" : "text-sky-500"}`}>{status?.label ?? "PAPER"} MODE</div>
        <p className="mt-1 text-sm text-slate-500">
          {current === "live" ? `Orders go to your ${status?.account?.label ?? "exchange"} account (${status?.account?.region}/${status?.account?.env}).` : "Simulated trading with virtual money. No exchange orders are sent."}
        </p>
      </div>
      {done && <p role="status" className="mt-4 rounded-lg border border-emerald-500/40 bg-emerald-500/10 p-3 text-sm text-emerald-600 dark:text-emerald-400">{done}</p>}

      {step === "pick" && <div className="mt-5 grid gap-3 sm:grid-cols-2">
        <button disabled={current === "paper" || loading} onClick={() => void choose("paper")}
          className={`rounded-xl border p-4 text-left transition disabled:cursor-default ${current === "paper" ? "border-sky-500 bg-sky-500/10" : "border-slate-300 hover:border-sky-500 dark:border-ink-600"}`}>
          <span className="flex items-center justify-between font-semibold">PAPER {current === "paper" && <span className="badge border-sky-500/50 text-sky-500">ACTIVE</span>}</span>
          <span className="mt-1 block text-sm text-slate-500">Simulated trading. Build your track record.</span>
        </button>
        <button disabled={current === "live" || loading} onClick={() => void choose("live")}
          className={`rounded-xl border p-4 text-left transition disabled:cursor-default ${current === "live" ? "border-red-500 bg-red-500/10" : "border-slate-300 hover:border-red-500 dark:border-ink-600"}`}>
          <span className="flex items-center justify-between font-semibold">LIVE {current === "live" && <span className="badge border-red-500/60 text-red-500">ACTIVE</span>}</span>
          <span className="mt-1 block text-sm text-slate-500">{current === "live" ? "Trading on your exchange account." : "Promote your paper setup to your exchange account."}</span>
        </button>
      </div>}

      {/* ---------- paper -> live wizard ---------- */}
      {target === "live" && step !== "pick" && <div className="mt-5 rounded-xl border border-slate-200 p-4 dark:border-ink-600/60">
        <ol className="mb-4 flex gap-2 text-xs" aria-label="Go live steps">
          {(["report", "setup", "confirm"] as const).map((s, i) => <li key={s} className={`flex-1 rounded-md px-2 py-1 text-center font-medium ${step === s ? "bg-sky-500/15 text-sky-500" : "bg-slate-100 text-slate-500 dark:bg-ink-900"}`}>{i + 1}. {s === "report" ? "Paper results" : s === "setup" ? "Account & capital" : "Confirm"}</li>)}
        </ol>

        {step === "report" && <div>
          <h3 className="font-semibold">Your paper trading record</h3>
          {!p ? <p className="mt-2 text-sm text-slate-500">{loading ? "Loading…" : "Unavailable."}</p> : <>
            <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
              <dt className="text-slate-500">Closed trades</dt><dd>{p.trades}{pol?.min_trades ? ` (real money needs ${pol.min_trades})` : ""}</dd>
              <dt className="text-slate-500">Days of history</dt><dd>{p.days.toFixed(1)}{pol?.min_days ? ` (needs ${pol.min_days})` : ""}</dd>
              <dt className="text-slate-500">Win rate</dt><dd>{pct(p.win_rate)}</dd>
              <dt className="text-slate-500">Profit factor</dt><dd>{num(p.profit_factor)}</dd>
              <dt className="text-slate-500">Total P&amp;L</dt><dd className={p.total_pnl >= 0 ? "text-up" : "text-down"}>{num(p.total_pnl)}</dd>
              <dt className="text-slate-500">Max drawdown</dt><dd>{pct(p.max_drawdown)}</dd>
              <dt className="text-slate-500">Open paper positions</dt><dd>{p.open_positions}</dd>
            </dl>
            <p className="mt-3 rounded-lg bg-slate-100 p-3 text-xs text-slate-600 dark:bg-ink-900 dark:text-slate-300">
              Your strategy, symbols and risk limits carry over unchanged. Paper positions do <b>not</b> transfer; a simulated fill cannot become a real one at the same price. Past paper results do not predict live results: real fills include slippage and fees.
            </p></>}
          <div className="mt-4 flex justify-end gap-2"><button className="btn" onClick={reset}>Cancel</button><button className="btn" onClick={() => setStep("setup")} disabled={!p}>Continue</button></div>
        </div>}

        {step === "setup" && <div>
          <h3 className="font-semibold">Exchange account &amp; capital</h3>
          {accounts.length === 0 ? <div className="mt-3 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-sm text-amber-600 dark:text-amber-400">
            You have not connected an exchange account yet.
            <button className="btn mt-2 block" onClick={() => { onClose(); onNavigate?.("accounts"); }}>Connect an exchange account</button></div> : <>
            <label className="mt-3 block text-sm">Trade on
              <select className="input mt-1 w-full" value={accountId ?? ""} onChange={(e) => { const id = Number(e.target.value); setAccountId(id); void validate("live", id, cap); }}>
                {accounts.map((a) => <option key={a.id} value={a.id}>{a.label} · {a.region} · {a.env === "live" ? "REAL MONEY" : "testnet"}</option>)}
              </select>
            </label>
            <label className="mt-3 block text-sm">Capital cap (USD){real ? " — required" : " — optional"}
              <input className="input mt-1 w-full" inputMode="decimal" value={cap} placeholder={real ? "e.g. 500" : "no cap"}
                onChange={(e) => setCap(e.target.value.replace(/[^0-9.]/g, ""))} onBlur={() => void validate("live")} />
              <span className="mt-1 block text-xs text-slate-500">The bot sizes trades as if the account held at most this amount, however much is in the wallet. Start small.</span>
            </label>
            {(p?.open_positions ?? 0) > 0 && <label className="mt-3 flex items-start gap-2 text-sm">
              <input type="checkbox" className="mt-1" checked={closePaper} onChange={(e) => setClosePaper(e.target.checked)} />
              <span>Close my {p?.open_positions} open paper position(s) when I switch</span></label>}
            {real && !val?.checks.some((c) => c.label === "Real-money trading" && c.ok) && val && <p className="mt-3 text-sm text-amber-500">Real-money trading is not available on this platform right now.</p>}
          </>}
          <div className="mt-4 flex justify-between gap-2"><button className="btn" onClick={() => setStep("report")}>Back</button>
            <button className="btn" disabled={!accountId || loading} onClick={async () => { await validate("live"); setStep("confirm"); }}>{loading ? "Checking…" : "Check readiness"}</button></div>
        </div>}

        {step === "confirm" && <div>
          <h3 className="font-semibold">Server readiness checks</h3>
          {loading && <p className="mt-2 text-sm text-slate-500">Checking your account and exchange…</p>}
          {val && <ul className="mt-3 space-y-2 text-sm">{val.checks.map((c) => <li key={c.label} className="flex items-start gap-2">
            <Check ok={c.ok} blocking={c.blocking} /><span><strong>{c.label}: {c.value}</strong>{!c.ok && c.detail && <span className="block text-slate-500">{c.detail}</span>}</span></li>)}</ul>}
          {val && !val.ready && <p className="mt-3 text-sm text-red-500">Fix the items marked ✕, then check again.</p>}
          {val?.ready && <>
            <div className={`mt-4 rounded-lg border p-3 text-sm ${real ? "border-red-500/60 bg-red-500/10 text-red-500" : "border-amber-500/50 bg-amber-500/10 text-amber-600 dark:text-amber-400"}`}>
              {real ? <><strong>Real money is at risk.</strong> The bot places real orders on {account?.label}. Every entry gets an exchange-side stop-loss, but losses can still exceed expectations (gaps, slippage, outages). The bot starts paused.</>
                : <>This is your exchange <strong>testnet</strong>: real order flow, fake money. The bot starts paused.</>}</div>
            <label className="mt-4 block text-sm">Your password
              <input className="input mt-1 w-full" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>
            <label className="mt-3 block text-sm">Type exactly <code className="font-bold">{LIVE_PHRASE}</code>
              <input className="input mt-1 w-full" value={phrase} onChange={(e) => setPhrase(e.target.value)} autoComplete="off" /></label>
            {real && <label className="mt-3 flex items-start gap-2 text-sm"><input type="checkbox" className="mt-1" checked={ack} onChange={(e) => setAck(e.target.checked)} />
              <span>I understand I am trading with real money, can lose all of it, and that no result is guaranteed.</span></label>}
          </>}
          {error && <p role="alert" className="mt-3 whitespace-pre-line break-words text-sm text-red-500">{error}</p>}
          <div className="mt-5 flex flex-wrap justify-between gap-2">
            <button className="btn" disabled={saving} onClick={() => setStep("setup")}>Back</button>
            <span className="flex gap-2">
              <button className="btn" disabled={loading || saving} onClick={() => void validate("live")}>Re-check</button>
              <button className="btn btn-danger" disabled={!canGoLive} onClick={() => void submit()}>{saving ? "Switching…" : "Go Live"}</button>
            </span>
          </div>
        </div>}
      </div>}

      {/* ---------- live -> paper ---------- */}
      {target === "paper" && <div className="mt-5 rounded-xl border border-slate-200 p-4 dark:border-ink-600/60">
        <h3 className="font-semibold">Switch back to PAPER</h3>
        <p className="mt-2 text-sm text-slate-500">Live trading stops and the bot returns to simulated trading. Your live history is kept and shows again if you go live later.</p>
        {loading && <p className="mt-2 text-sm text-slate-500">Checking…</p>}
        {val && <ul className="mt-3 space-y-2 text-sm">{val.checks.map((c) => <li key={c.label} className="flex items-start gap-2"><Check ok={c.ok} blocking={c.blocking} />
          <span><strong>{c.label}: {c.value}</strong>{!c.ok && c.detail && <span className="block text-slate-500">{c.detail}</span>}</span></li>)}</ul>}
        {error && <p role="alert" className="mt-3 whitespace-pre-line text-sm text-red-500">{error}</p>}
        <div className="mt-5 flex justify-end gap-2"><button className="btn" onClick={reset}>Cancel</button>
          <button className="btn" disabled={!val?.ready || saving} onClick={() => void submit()}>{saving ? "Switching…" : "Confirm PAPER"}</button></div>
      </div>}

      {step === "pick" && error && <p role="alert" className="mt-3 text-sm text-red-500">{error}</p>}
      {step === "pick" && <div className="mt-5 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500">
        <span>Real-money switching needs {pol ? `${pol.min_trades} paper trades over ${pol.min_days} days, ` : ""}a connected key and your password.</span>
        <button className="btn" onClick={() => { onClose(); onNavigate?.("accounts"); }}>Exchange accounts</button></div>}
    </section>
  </div>;
}
