import { useEffect, useState } from "react";
import { Alert, Panel } from "../components/ui";
import { useDashboard } from "../hooks/dashboard";
import { useToast } from "../hooks/toast";
import { api, clearToken, setToken, UserSettings } from "../lib/api";

const RISK_FIELDS: Array<[string, string, number, string]> = [
  ["risk_per_trade", "Risk per trade (fraction of equity)", 0.001, "0.01 = 1%"],
  ["leverage", "Leverage (x)", 1, ""],
  ["max_open_positions", "Max open positions", 1, ""],
  ["max_same_direction", "Max same-direction positions", 1, "crypto is correlated"],
  ["daily_loss_limit", "Daily loss limit (fraction)", 0.001, "no new entries after this loss"],
  ["max_drawdown_halt", "Max drawdown halt (fraction)", 0.01, "closes everything and halts"],
];

export function Settings() {
  const toast = useToast();
  const { refresh } = useDashboard();
  const [s, setS] = useState<UserSettings | null>(null);
  const [risk, setRisk] = useState<Record<string, string>>({});
  const [syms, setSyms] = useState<string[]>([]);
  const [paperEq, setPaperEq] = useState("");
  const [cap, setCap] = useState("");
  const [chat, setChat] = useState("");
  const [err, setErr] = useState("");
  const [saving, setSaving] = useState(false);
  const [cur, setCur] = useState(""); const [nw, setNw] = useState(""); const [pwMsg, setPwMsg] = useState("");

  const apply = (v: UserSettings) => {
    setS(v); setSyms(v.symbols); setPaperEq(String(v.paper_equity)); setCap(v.live_capital_cap ? String(v.live_capital_cap) : "");
    setChat(v.telegram_chat_id); setRisk(Object.fromEntries(Object.entries(v.risk).map(([k, x]) => [k, String(x)])));
  };
  useEffect(() => { api.settings().then(apply).catch((e) => setErr((e as Error).message)); }, []);

  const save = async () => {
    setSaving(true); setErr("");
    try {
      const r = Object.fromEntries(RISK_FIELDS.map(([k]) => [k, Number(risk[k])]));
      const body: Parameters<typeof api.saveSettings>[0] = { symbols: syms, risk: r, live_capital_cap: cap ? Number(cap) : 0, telegram_chat_id: chat };
      if (s && Number(paperEq) !== s.paper_equity) body.paper_equity = Number(paperEq);
      apply(await api.saveSettings(body));
      toast("Settings saved. They apply on the bot's next cycle."); await refresh();
    } catch (e) { setErr((e as Error).message); }
    finally { setSaving(false); }
  };
  const changePw = async () => {
    setPwMsg("");
    try { const r = await api.changePassword(cur, nw); setToken(r.token); setCur(""); setNw(""); setPwMsg("Password changed. Other sessions were signed out."); }
    catch (e) { setPwMsg((e as Error).message); }
  };
  const signOutAll = async () => { await api.logoutAll().catch(() => undefined); clearToken(); window.dispatchEvent(new Event("cq-auth-lost")); };

  if (!s) return err ? <Alert>{err}</Alert> : <p className="text-sm text-slate-500">Loading…</p>;
  const lim = (k: string) => s.limits[k];

  return <div className="space-y-4">
    <Panel title="Trading settings" right={<span className="text-xs text-slate-500">Applies to paper and live</span>}>
      <p className="mb-4 text-xs text-slate-500">The entry/exit strategy is managed by CryptoQuant and identical for everyone. You control which markets it trades and how much it may risk, within platform limits.</p>
      <h3 className="mb-2 text-sm font-semibold">Symbols</h3>
      <div className="flex flex-wrap gap-2">{s.symbol_universe.map((x) => <label key={x} className={`chip cursor-pointer border ${syms.includes(x) ? "chip-on border-sky-500/50" : "border-slate-300 dark:border-ink-600"}`}>
        <input type="checkbox" className="sr-only" checked={syms.includes(x)} onChange={() => setSyms(syms.includes(x) ? syms.filter((y) => y !== x) : [...syms, x])} />{x}</label>)}</div>
      <h3 className="mb-2 mt-5 text-sm font-semibold">Risk</h3>
      <div className="grid gap-3 sm:grid-cols-2">{RISK_FIELDS.map(([k, label, step, hint]) => <label key={k} className="text-sm">{label}
        <input className="input mt-1 w-full" type="number" step={step} min={lim(k)?.[0]} max={lim(k)?.[1]} value={risk[k] ?? ""} onChange={(e) => setRisk({ ...risk, [k]: e.target.value })} />
        <span className="text-xs text-slate-500">allowed {lim(k)?.[0]}–{lim(k)?.[1]}{hint ? ` · ${hint}` : ""}</span></label>)}</div>
      <h3 className="mb-2 mt-5 text-sm font-semibold">Capital</h3>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="text-sm">Paper starting balance<input className="input mt-1 w-full" type="number" value={paperEq} onChange={(e) => setPaperEq(e.target.value)} />
          <span className="text-xs text-slate-500">Locked once paper trading has started, so your track record stays honest.</span></label>
        <label className="text-sm">Live capital cap<input className="input mt-1 w-full" type="number" value={cap} placeholder="none" onChange={(e) => setCap(e.target.value)} />
          <span className="text-xs text-slate-500">Trades are sized as if the account held at most this. Required for real money.</span></label>
      </div>
      {s.platform.telegram_enabled && <label className="mt-5 block text-sm">Telegram chat id (optional alerts)<input className="input mt-1 w-full sm:w-1/2" value={chat} onChange={(e) => setChat(e.target.value)} /></label>}
      {err && <p role="alert" className="mt-3 text-sm text-red-500">{err}</p>}
      <div className="mt-5 flex justify-end"><button className="btn" disabled={saving || syms.length === 0} onClick={() => void save()}>{saving ? "Saving…" : "Save settings"}</button></div>
    </Panel>

    <Panel title="Security">
      <div className="grid gap-3 sm:grid-cols-3">
        <label className="text-sm">Current password<input className="input mt-1 w-full" type="password" autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} /></label>
        <label className="text-sm">New password<input className="input mt-1 w-full" type="password" autoComplete="new-password" value={nw} onChange={(e) => setNw(e.target.value)} /></label>
        <div className="flex items-end"><button className="btn w-full" disabled={!cur || !nw} onClick={() => void changePw()}>Change password</button></div>
      </div>
      {pwMsg && <p className="mt-2 text-sm text-slate-500" role="status">{pwMsg}</p>}
      <div className="mt-4 border-t border-slate-200 pt-4 dark:border-ink-700"><button className="btn" onClick={() => void signOutAll()}>Sign out of all devices</button></div>
    </Panel>
  </div>;
}
