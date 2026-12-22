import { useState } from "react";
import { useDashboard } from "../hooks/dashboard";
import { useToast } from "../hooks/toast";
import { api } from "../lib/api";

export function Controls() {
  const { status, refresh } = useDashboard();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [typed, setTyped] = useState("");

  const send = async (a: "pause" | "resume" | "kill") => {
    setBusy(true);
    try {
      await api.control(a);
      toast(a === "kill"
        ? "Kill switch sent. Your bot will flatten all positions and halt within seconds."
        : `Command "${a}" sent. Your bot applies it within a few seconds.`);
      await refresh();
    } catch (e) {
      toast(`Command failed: ${(e as Error).message}`, "err");
    } finally {
      setBusy(false); setConfirming(false); setTyped("");
    }
  };
  const state = status?.state;

  return (
    <>
      <div className="flex items-center gap-2">
        <button className="btn" disabled={busy || state === "paused" || state === "halted"} onClick={() => void send("pause")}>Pause</button>
        <button className="btn" disabled={busy || state === "running"} onClick={() => void send("resume")}>Resume</button>
        <button className="btn btn-danger" disabled={busy} onClick={() => setConfirming(true)}>Kill switch</button>
      </div>
      {confirming && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
          <div className="panel w-full max-w-md p-6">
            <h3 className="text-lg font-semibold text-red-500">Kill switch</h3>
            <p className="mt-2 text-sm text-slate-600 dark:text-slate-300">
              This closes <b>all open positions</b>, cancels <b>all orders</b>, and halts the bot until you press Resume.
              Type <b>KILL</b> to confirm.
            </p>
            <input className="input mt-4 w-full" autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="KILL" />
            <div className="mt-4 flex justify-end gap-2">
              <button className="btn" onClick={() => { setConfirming(false); setTyped(""); }}>Cancel</button>
              <button className="btn btn-danger" disabled={typed !== "KILL" || busy} onClick={() => void send("kill")}>Close everything &amp; halt</button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
