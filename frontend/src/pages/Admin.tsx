import { useCallback, useEffect, useState } from "react";
import { Alert, Col, DataTable, Kpi, Panel } from "../components/ui";
import { useToast } from "../hooks/toast";
import { AdminOverview, AdminUser, api } from "../lib/api";
import { fmtTime } from "../lib/format";

export function Admin() {
  const toast = useToast();
  const [ov, setOv] = useState<AdminOverview | null>(null);
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [err, setErr] = useState("");
  const load = useCallback(async () => {
    try { const [o, u] = await Promise.all([api.adminOverview(), api.adminUsers()]); setOv(o); setUsers(u); setErr(""); }
    catch (e) { setErr((e as Error).message); }
  }, []);
  useEffect(() => { void load(); const t = window.setInterval(() => void load(), 10000); return () => window.clearInterval(t); }, [load]);

  const act = async (fn: () => Promise<unknown>, ok: string) => { try { await fn(); toast(ok); await load(); } catch (e) { toast((e as Error).message, "err"); } };
  const cols: Col<AdminUser>[] = [
    { header: "Email", cell: (u) => u.email }, { header: "Role", cell: (u) => u.role }, { header: "Mode", cell: (u) => u.mode.toUpperCase() },
    { header: "Bot", cell: (u) => u.engine }, { header: "Status", cell: (u) => u.status, cls: (u) => (u.status === "suspended" ? "text-down" : "") },
    { header: "Last login", cell: (u) => (u.last_login_at ? fmtTime(u.last_login_at) : "–") },
    { header: "", cell: (u) => u.role === "admin" ? null : <button className="btn !py-0.5" onClick={() => void act(() => api.adminSetStatus(u.id, u.status === "active" ? "suspended" : "active"), `User ${u.status === "active" ? "suspended" : "reactivated"}.`)}>{u.status === "active" ? "Suspend" : "Reactivate"}</button> },
  ];
  return <div className="space-y-4">
    {err && <Alert>{err}</Alert>}
    {ov?.halt_live && <Alert>Live trading is HALTED platform-wide. New live entries are blocked for every user.</Alert>}
    <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
      <Kpi label="Users" value={ov?.users ?? "–"} sub={`${ov?.active ?? 0} active`} /><Kpi label="Live bots" value={ov?.live_bots ?? "–"} />
      <Kpi label="Paper bots" value={ov?.paper_bots ?? "–"} /><Kpi label="Real money" value={ov ? (ov.allow_real_money ? "enabled" : "disabled") : "–"} sub="ALLOW_REAL_MONEY" />
    </div>
    <Panel title="Emergency control" right={<button className={`btn ${ov?.halt_live ? "" : "btn-danger"}`} onClick={() => void act(() => api.adminHaltLive(!ov?.halt_live), ov?.halt_live ? "Live trading resumed." : "Live entries halted for everyone.")}>{ov?.halt_live ? "Lift live halt" : "Halt all live entries"}</button>}>
      <p className="text-sm text-slate-500">Halting blocks new live entries for every user immediately. Open positions keep their exchange-side stops. To flatten a user, use <code>python -m cryptoquant.main kill --email …</code>.</p>
    </Panel>
    <Panel title="Workers"><DataTable rows={ov?.workers ?? []} rowKey={(w) => w.id} empty="No worker has reported in. Is `python -m cryptoquant.main run` running?" cols={[
      { header: "Worker", cell: (w) => w.id }, { header: "Bots", cell: (w) => w.bots }, { header: "Feeds", cell: (w) => w.feeds.join(", ") },
      { header: "Seen", cell: (w) => fmtTime(w.ts) }, { header: "State", cell: (w) => (w.alive ? "alive" : "stale"), cls: (w) => (w.alive ? "text-up" : "text-down") }]} /></Panel>
    <Panel title="Users"><DataTable rows={users} cols={cols} rowKey={(u) => u.id} empty="No users." pageSize={25} /></Panel>
  </div>;
}
