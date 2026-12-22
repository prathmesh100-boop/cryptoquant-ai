import { useCallback, useEffect, useState } from "react";
import { Alert, Panel } from "../components/ui";
import { useToast } from "../hooks/toast";
import { api, Balance, ExchangeAccount } from "../lib/api";
import { fmtTime, num } from "../lib/format";

const blank = { label: "", region: "india", env: "testnet", api_key: "", api_secret: "", attest: false, password: "" };

export function Accounts() {
  const toast = useToast();
  const [list, setList] = useState<ExchangeAccount[]>([]);
  const [egress, setEgress] = useState("");
  const [f, setF] = useState(blank);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [balances, setBalances] = useState<Record<number, Balance[]>>({});
  const [del, setDel] = useState<{ id: number; pw: string } | null>(null);

  const load = useCallback(async () => {
    try { const r = await api.accounts(); setList(r.accounts); setEgress(r.egress_ip); }
    catch (e) { setErr((e as Error).message); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const add = async () => {
    setBusy(true); setErr("");
    try {
      const r = await api.addAccount({ label: f.label.trim(), region: f.region, env: f.env, api_key: f.api_key.trim(),
        api_secret: f.api_secret.trim(), no_withdraw_attested: f.attest, password: f.password });
      setBalances((b) => ({ ...b, [r.account.id]: r.balances }));
      setF(blank); toast("Exchange account verified and saved. Your secret is stored encrypted and never shown again.");
      await load();
    } catch (e) { setErr((e as Error).message); }
    finally { setBusy(false); }
  };
  const verify = async (a: ExchangeAccount) => {
    try { const r = await api.verifyAccount(a.id); setBalances((b) => ({ ...b, [a.id]: r.balances })); toast(r.status === "verified" ? "Connection OK." : r.error, r.status === "verified" ? "ok" : "err"); await load(); }
    catch (e) { toast((e as Error).message, "err"); }
  };
  const remove = async () => {
    if (!del) return;
    try { await api.deleteAccount(del.id, del.pw); setDel(null); toast("Account removed."); await load(); }
    catch (e) { toast((e as Error).message, "err"); }
  };
  const ready = f.label.trim() && f.api_key.trim().length >= 8 && f.api_secret.trim().length >= 8 && f.attest && f.password;

  return <div className="space-y-4">
    <Panel title="Your exchange accounts">
      {list.length === 0 ? <p className="py-4 text-center text-sm text-slate-500">No exchange account connected. You can trade on paper without one.</p> :
        <ul className="divide-y divide-slate-200 dark:divide-ink-700">{list.map((a) => <li key={a.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
          <div>
            <div className="font-medium">{a.label} <span className={`badge ml-1 ${a.env === "live" ? "border-red-500/60 text-red-500" : "border-amber-500/50 text-amber-500"}`}>{a.env === "live" ? "REAL MONEY" : "TESTNET"}</span>
              <span className={`badge ml-1 ${a.status === "verified" ? "border-emerald-500/50 text-emerald-500" : "border-red-500/50 text-red-500"}`}>{a.status}</span></div>
            <div className="text-xs text-slate-500">{a.region} · key {a.key_hint} · {a.last_verified_at ? `checked ${fmtTime(a.last_verified_at)}` : "not checked"}</div>
            {a.last_error && <div className="mt-1 text-xs text-red-500">{a.last_error}</div>}
            {balances[a.id]?.length ? <div className="mt-1 text-xs text-slate-500">{balances[a.id].map((b) => `${b.asset}: ${num(b.balance)}`).join(" · ")}</div> : null}
          </div>
          <div className="flex gap-2">
            <button className="btn" onClick={() => void verify(a)}>Test connection</button>
            <button className="btn border-red-500/50 text-red-500" onClick={() => setDel({ id: a.id, pw: "" })}>Remove</button>
          </div>
        </li>)}</ul>}
      {del && <div className="mt-3 rounded-lg border border-red-500/40 bg-red-500/5 p-3 text-sm">
        <p>Confirm with your password to delete this account's stored key.</p>
        <div className="mt-2 flex gap-2"><input className="input flex-1" type="password" value={del.pw} onChange={(e) => setDel({ ...del, pw: e.target.value })} aria-label="Password to confirm removal" />
          <button className="btn" onClick={() => setDel(null)}>Cancel</button><button className="btn btn-danger" disabled={!del.pw} onClick={() => void remove()}>Delete</button></div></div>}
    </Panel>

    <Panel title="Connect an exchange account">
      <Alert kind="warn">Create the API key on the exchange with <b>trading permission only</b>. Never enable withdrawals.
        {egress ? <> If the exchange asks for an IP whitelist, use this server address: <code className="font-bold">{egress}</code>.</> : null}</Alert>
      <div className="mt-4 grid gap-3 sm:grid-cols-3">
        <label className="text-sm">Label<input className="input mt-1 w-full" value={f.label} onChange={(e) => setF({ ...f, label: e.target.value })} placeholder="My testnet key" /></label>
        <label className="text-sm">Region<select className="input mt-1 w-full" value={f.region} onChange={(e) => setF({ ...f, region: e.target.value })}><option value="india">Delta India</option><option value="global">Delta Global</option></select></label>
        <label className="text-sm">Environment<select className="input mt-1 w-full" value={f.env} onChange={(e) => setF({ ...f, env: e.target.value })}><option value="testnet">Testnet (fake money)</option><option value="live">Live (real money)</option></select></label>
        <label className="text-sm sm:col-span-3">API key<input className="input mt-1 w-full" autoComplete="off" value={f.api_key} onChange={(e) => setF({ ...f, api_key: e.target.value })} /></label>
        <label className="text-sm sm:col-span-3">API secret<input className="input mt-1 w-full" type="password" autoComplete="off" value={f.api_secret} onChange={(e) => setF({ ...f, api_secret: e.target.value })} /></label>
        <label className="flex items-start gap-2 text-sm sm:col-span-3"><input type="checkbox" className="mt-1" checked={f.attest} onChange={(e) => setF({ ...f, attest: e.target.checked })} />
          <span>This key has <b>no withdrawal permission</b>. I understand CryptoQuant can place and cancel orders with it.</span></label>
        <label className="text-sm sm:col-span-2">Your CryptoQuant password<input className="input mt-1 w-full" type="password" autoComplete="current-password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></label>
        <div className="flex items-end"><button className="btn w-full" disabled={!ready || busy} onClick={() => void add()}>{busy ? "Verifying with exchange…" : "Verify & save"}</button></div>
      </div>
      {err && <p role="alert" className="mt-3 text-sm text-red-500">{err}</p>}
      <p className="mt-3 text-xs text-slate-500">Keys are verified with a signed request, encrypted at rest, and never returned to the browser again. Start with a testnet key.</p>
    </Panel>
  </div>;
}
