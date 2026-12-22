import { ReactNode, useState } from "react";
import { Status } from "../lib/api";
import { pct } from "../lib/format";

export function Kpi({ label, value, sub, tone = "" }: { label: string; value: ReactNode; sub?: ReactNode; tone?: string }) {
  return (
    <div className="panel p-4">
      <div className="panel-title">{label}</div>
      <div className={`mt-1 text-2xl font-semibold tabular-nums ${tone}`}>{value}</div>
      {sub != null && <div className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">{sub}</div>}
    </div>
  );
}

export function Panel({ title, right, children, className = "" }: { title?: string; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`panel p-4 ${className}`}>
      {(title || right) && (
        <div className="mb-3 flex items-center justify-between gap-2">
          <h2 className="panel-title">{title}</h2>
          {right}
        </div>
      )}
      {children}
    </section>
  );
}

const modeTone: Record<string, string> = {
  PAPER: "border-sky-500/50 text-sky-500",
  TESTNET: "border-amber-500/50 text-amber-500",
  LIVE: "border-red-500 text-red-500 bg-red-500/10",
};
const stateTone: Record<string, string> = {
  running: "border-emerald-500/50 text-emerald-500",
  paused: "border-amber-500/50 text-amber-500",
  halted: "border-red-500/60 text-red-500",
  offline: "border-slate-500/50 text-slate-400",
};
export const ModeBadge = ({ label }: { label?: string }) =>
  label ? <span className={`badge ${modeTone[label] ?? ""}`}>{label}</span> : null;
export const StateBadge = ({ state }: { state: string }) => (
  <span className={`badge ${stateTone[state] ?? stateTone.offline}`}>
    <span className="h-1.5 w-1.5 rounded-full bg-current" />{state}
  </span>
);

export const SideBadge = ({ side }: { side: string }) => (
  <span className={`font-semibold ${side === "LONG" ? "text-up" : "text-down"}`}>{side}</span>
);

export function Dot({ ok, label, title }: { ok: boolean | "warn"; label: string; title?: string }) {
  const c = ok === true ? "bg-emerald-500" : ok === "warn" ? "bg-amber-500" : "bg-red-500";
  return (
    <span className="flex items-center gap-1.5 text-xs text-slate-500 dark:text-slate-400" title={title}>
      <span className={`h-2 w-2 rounded-full ${c} ${ok === true ? "" : "animate-pulse"}`} />{label}
    </span>
  );
}

export function Alert({ kind = "err", children }: { kind?: "err" | "warn" | "success"; children: ReactNode }) {
  return (
    <div className={`rounded-lg border px-4 py-2.5 text-sm ${kind === "err"
      ? "border-red-500/50 bg-red-500/10 text-red-600 dark:text-red-300"
      : kind === "success" ? "border-emerald-500/50 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
        : "border-amber-500/50 bg-amber-500/10 text-amber-700 dark:text-amber-300"}`}>
      {children}
    </div>
  );
}

export function Gauge({ label, used, limit, fmt = (v: number) => pct(v), hint }: {
  label: string; used: number; limit: number; fmt?: (v: number) => string; hint?: string;
}) {
  const ratio = limit > 0 ? Math.min(Math.max(used / limit, 0), 1) : 0;
  const color = ratio < 0.5 ? "bg-emerald-500" : ratio < 0.8 ? "bg-amber-500" : "bg-red-500";
  return (
    <div>
      <div className="mb-1 flex justify-between text-sm">
        <span>{label}</span>
        <span className="tabular-nums text-slate-500 dark:text-slate-400">{fmt(used)} / {fmt(limit)}</span>
      </div>
      <div className="h-2.5 overflow-hidden rounded-full bg-slate-200 dark:bg-ink-700">
        <div className={`h-full rounded-full transition-all ${color}`} style={{ width: `${ratio * 100}%` }} />
      </div>
      {hint && <div className="mt-1 text-xs text-slate-500">{hint}</div>}
    </div>
  );
}

export interface Col<T> { header: string; cell: (r: T) => ReactNode; right?: boolean; cls?: (r: T) => string }

export function DataTable<T>({ rows, cols, empty, rowKey, pageSize }: {
  rows: T[]; cols: Col<T>[]; empty: string; rowKey: (r: T) => string | number; pageSize?: number;
}) {
  const [page, setPage] = useState(0);
  if (!rows.length) return <div className="py-6 text-center text-sm text-slate-500">{empty}</div>;
  const pages = pageSize ? Math.ceil(rows.length / pageSize) : 1;
  const cur = Math.min(page, pages - 1);
  const view = pageSize ? rows.slice(cur * pageSize, (cur + 1) * pageSize) : rows;
  return (
    <div>
      <div className="overflow-x-auto">
        <table className="w-full border-collapse">
          <thead>
            <tr className="border-b border-slate-200 dark:border-ink-600/60">
              {cols.map((c) => <th key={c.header} className={c.right ? "!text-right" : ""}>{c.header}</th>)}
            </tr>
          </thead>
          <tbody>
            {view.map((r) => (
              <tr key={rowKey(r)} className="border-b border-slate-100 last:border-0 hover:bg-slate-50 dark:border-ink-700/70 dark:hover:bg-ink-700/40">
                {cols.map((c) => (
                  <td key={c.header} className={`${c.right ? "text-right tabular-nums" : ""} ${c.cls?.(r) ?? ""}`}>{c.cell(r)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {pages > 1 && (
        <div className="mt-3 flex items-center justify-end gap-2 text-sm">
          <button className="btn !px-2 !py-1" disabled={cur === 0} onClick={() => setPage(cur - 1)}>Prev</button>
          <span className="text-slate-500">{cur + 1} / {pages}</span>
          <button className="btn !px-2 !py-1" disabled={cur >= pages - 1} onClick={() => setPage(cur + 1)}>Next</button>
        </div>
      )}
    </div>
  );
}

export function statusHeadline(s: Status | null): string {
  if (!s) return "Connecting…";
  return `${s.label} · ${s.state}`;
}
