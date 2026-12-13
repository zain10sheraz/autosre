"use client";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Badge, Card, Stat, statusTone } from "@/components/ui";
import { Summary, ago, api, isGuest } from "@/lib/api";

export default function Incidents() {
  const [rows, setRows] = useState<Summary[] | null>(null);
  const [error, setError] = useState("");
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [guest, setGuest] = useState(false);
  useEffect(() => setGuest(isGuest()), []);

  const load = useCallback(() => {
    api<Summary[]>("/incidents").then((r) => { setRows(r); setError(""); }).catch((e) => setError(String(e.message ?? e)));
  }, []);
  useEffect(() => {
    load();
    const t = setInterval(load, 4000);
    return () => clearInterval(t);
  }, [load]);

  const [demoTypes, setDemoTypes] = useState<string[]>([]);
  const [demoType, setDemoType] = useState("");
  const [demoMsg, setDemoMsg] = useState("");
  useEffect(() => {
    api<{ enabled: boolean; types: string[] }>("/demo")
      .then((d) => { setDemoTypes(d.enabled ? d.types : []); setDemoType(d.types[0] ?? ""); })
      .catch(() => undefined);
  }, []);
  async function demo(kind: "inject" | "revert") {
    try {
      const r = await api<{ message: string }>(`/demo/${kind}`, { method: "POST", body: JSON.stringify({ type: demoType }) });
      setDemoMsg(r.message);
    } catch (e) {
      setDemoMsg(String((e as Error).message));
    }
  }

  async function start() {
    setBusy(true);
    try {
      const body = title.trim() ? { title: title.trim() } : {};
      const s = await api<Summary>("/incidents", { method: "POST", body: JSON.stringify(body) });
      window.location.href = `/dashboard/incidents/${s.id}`;
    } catch (e) {
      setError(String((e as Error).message));
      setBusy(false);
    }
  }

  const all = rows ?? [];
  const waiting = all.filter((r) => r.awaiting_approval).length;
  const running = all.filter((r) => r.run_status === "running").length;
  const queued = all.filter((r) => r.run_status === "queued").length;
  const fixed = all.filter((r) => r.status === "pr_opened" || r.status === "fix_ready").length;

  return (
    <>
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-slate-900">Incidents</h1>
        <p className="mt-1 text-sm text-slate-500">Everything AutoSRE has investigated, updated live.</p>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Total incidents" value={String(all.length)} />
        <Stat label="Running now" value={String(running)} hint={queued ? `${queued} waiting in the queue` : "queue empty"} />
        <Stat label="Awaiting approval" value={String(waiting)} hint={waiting ? "needs a human" : "all clear"} />
        <Stat label="Fix ready / PR opened" value={String(fixed)} />
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        {guest ? (
          <Card title="Read-only guest session">
            <p className="text-sm text-slate-600">You can open any incident, its live trace and postmortem. Starting investigations and approving fixes needs the administrator account.</p>
          </Card>
        ) : (
        <Card title="Start an investigation">
          <div className="flex gap-2">
            <input className="input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Alert title (empty = build it from Prometheus)" />
            <button onClick={start} disabled={busy} className="btn btn-primary shrink-0">{busy ? "Starting…" : "Investigate"}</button>
          </div>
          <p className="mt-2 text-xs text-slate-500">Investigations run one at a time; extra requests wait in a short queue.</p>
        </Card>
        )}
        {!guest && demoTypes.length > 0 && (
          <Card title="Demo: break ShopLite on purpose">
            <div className="flex flex-wrap items-center gap-2">
              <select value={demoType} onChange={(e) => setDemoType(e.target.value)} className="input w-auto">
                {demoTypes.map((t) => <option key={t}>{t}</option>)}
              </select>
              <button onClick={() => demo("inject")} className="btn btn-danger">Inject fault</button>
              <button onClick={() => demo("revert")} className="btn btn-outline">Revert</button>
            </div>
            {demoMsg && <p className="mt-3 text-sm text-slate-500">{demoMsg}</p>}
          </Card>
        )}
      </div>
      {error && <p role="alert" className="rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700 ring-1 ring-red-600/20">{error}</p>}

      <Card title={`All incidents (${all.length})`}>
        {rows === null ? (
          <p className="text-sm text-slate-500">Loading…</p>
        ) : all.length === 0 ? (
          <p className="py-8 text-center text-sm text-slate-500">No incidents yet. Start an investigation above.</p>
        ) : (
          <div className="-mx-5 overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 text-xs uppercase tracking-wide text-slate-500">
                <tr>{["Incident", "Run", "Status", "Service", "Fix", "Decision", "Updated"].map((h) => <th key={h} className="px-5 py-2.5 font-medium">{h}</th>)}</tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {all.map((r) => (
                  <tr key={r.id} className="hover:bg-slate-50">
                    <td className="px-5 py-3"><Link className="font-medium text-brand-600 hover:underline" href={`/dashboard/incidents/${r.id}`}>{r.id}</Link></td>
                    <td className="px-5"><Badge tone={statusTone(r.run_status === "done" ? null : r.run_status)}>{r.run_status}</Badge></td>
                    <td className="px-5">{r.status ? <Badge tone={statusTone(r.status)}>{r.status}</Badge> : "—"}</td>
                    <td className="px-5 text-slate-700">{r.service ?? "—"}</td>
                    <td className="px-5 text-slate-700">{r.fix_kind ?? "—"}</td>
                    <td className="px-5">{r.awaiting_approval ? <Badge tone="amber">awaiting approval</Badge> : r.decision ? <Badge tone={r.decision === "approved" ? "green" : "red"}>{r.decision}</Badge> : "—"}</td>
                    <td className="px-5 text-slate-500">{ago(r.updated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}
