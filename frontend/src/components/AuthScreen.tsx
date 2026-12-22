import { useState } from "react";
import { api, setToken } from "../lib/api";

export function AuthScreen({ onDone }: { onDone: () => void }) {
  const [tab, setTab] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [terms, setTerms] = useState(false);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    setErr("");
    if (tab === "register" && pw !== pw2) { setErr("Passwords do not match."); return; }
    setBusy(true);
    try {
      const r = tab === "login" ? await api.login(email.trim(), pw) : await api.register(email.trim(), pw, terms);
      setToken(r.token);
      onDone();
    } catch (e) { setErr((e as Error).message); }
    finally { setBusy(false); }
  };
  const ready = email.includes("@") && pw.length > 0 && (tab === "login" || (pw2.length > 0 && terms));

  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <div className="panel w-full max-w-sm p-6">
        <h1 className="text-xl font-semibold">CryptoQuant <span className="text-sky-500">AI</span></h1>
        <div className="mt-4 grid grid-cols-2 gap-1 rounded-lg bg-slate-100 p-1 dark:bg-ink-900" role="tablist">
          {(["login", "register"] as const).map((t) => (
            <button key={t} role="tab" aria-selected={tab === t} onClick={() => { setTab(t); setErr(""); }}
              className={`rounded-md py-1.5 text-sm font-medium ${tab === t ? "bg-white shadow dark:bg-ink-700" : "text-slate-500"}`}>
              {t === "login" ? "Sign in" : "Create account"}
            </button>
          ))}
        </div>
        <form className="mt-4 space-y-3" onSubmit={(e) => { e.preventDefault(); if (ready && !busy) void submit(); }}>
          <label className="block text-sm">Email
            <input className="input mt-1 w-full" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} />
          </label>
          <label className="block text-sm">Password
            <input className="input mt-1 w-full" type="password" autoComplete={tab === "login" ? "current-password" : "new-password"}
              value={pw} onChange={(e) => setPw(e.target.value)} />
          </label>
          {tab === "register" && <>
            <label className="block text-sm">Confirm password
              <input className="input mt-1 w-full" type="password" autoComplete="new-password" value={pw2} onChange={(e) => setPw2(e.target.value)} />
            </label>
            <p className="text-xs text-slate-500">At least 10 characters, mixing letters with numbers or symbols.</p>
            <label className="flex items-start gap-2 text-xs text-slate-600 dark:text-slate-300">
              <input type="checkbox" className="mt-0.5" checked={terms} onChange={(e) => setTerms(e.target.checked)} />
              <span>I understand that trading crypto futures carries a high risk of loss, that no strategy guarantees profit, and I accept the terms of service.</span>
            </label>
          </>}
          {err && <p role="alert" className="text-sm text-red-500">{err}</p>}
          <button className="btn w-full" type="submit" disabled={!ready || busy}>
            {busy ? "Please wait…" : tab === "login" ? "Sign in" : "Create account"}
          </button>
        </form>
        <p className="mt-4 text-xs text-slate-500">New accounts start in <b>paper trading</b>, with no exchange connection needed.</p>
      </div>
    </div>
  );
}
