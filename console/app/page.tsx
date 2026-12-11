"use client";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Badge, Card, btn, statusTone } from "@/components/ui";
import { Summary, ago, api } from "@/lib/api";

export default function Incidents() {
  const [rows, setRows] = useState<Summary[]>([]);
  const [error, setError] = useState("");
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api<Summary[]>("/incidents").then((r) => { setRows(r); setError(""); }).catch((e) => setError(String(e)));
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
      const r = await api<{ message: string }>(`/demo/${kind}`, {
        method: "POST", auth: true, body: JSON.stringify({ type: demoType }),
      });
      setDemoMsg(r.message);
    } catch (e) {
      setDemoMsg(String(e));
    }
  }

  async function start() {
    setBusy(true);
    try {
      const body = title.trim() ? { title: title.trim() } : {};
      const s = await api<Summary>("/incidents", { method: "POST", body: JSON.stringify(body), auth: true });
      window.location.href = `/incidents/${s.id}`;
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {demoTypes.length > 0 && (
        <Card title="Demo: break ShopLite on purpose">
          <div className="flex flex-wrap items-center gap-2">
            <select value={demoType} onChange={(e) => setDemoType(e.target.value)} className="rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-sm">
              {demoTypes.map((t) => <option key={t}>{t}</option>)}
            </select>
            <button onClick={() => demo("inject")} className={`${btn} bg-red-600 hover:bg-red-500`}>Inject fault</button>
            <button onClick={() => demo("revert")} className={`${btn} bg-slate-600 hover:bg-slate-500`}>Revert</button>
            <span className="text-sm text-slate-400">{demoMsg}</span>
          </div>
        </Card>
      )}
      <Card title="Start an investigation">
        <div className="flex gap-2">
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Alert title (empty = build the alert from Prometheus)"
            className="flex-1 rounded border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm"
          />
          <button onClick={start} disabled={busy} className={`${btn} bg-sky-600 hover:bg-sky-500`}>
            {busy ? "starting…" : "Investigate"}
          </button>
        </div>
        {error && <p className="mt-2 text-sm text-red-400">{error}</p>}
      </Card>
      <Card title={`Incidents (${rows.length})`}>
        {rows.length === 0 ? (
          <p className="text-sm text-slate-400">No incidents yet.</p>
        ) : (
          <table className="w-full text-left text-sm">
            <thead className="text-xs uppercase text-slate-500">
              <tr><th className="py-1">Incident</th><th>Run</th><th>Status</th><th>Service</th><th>Fix</th><th>Decision</th><th>Updated</th></tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className="border-t border-slate-800 hover:bg-slate-800/40">
                  <td className="py-2"><Link className="text-sky-400 hover:underline" href={`/incidents/${r.id}`}>{r.id}</Link></td>
                  <td><Badge tone={statusTone(r.run_status === "done" ? null : r.run_status)}>{r.run_status}</Badge></td>
                  <td>{r.status ? <Badge tone={statusTone(r.status)}>{r.status}</Badge> : "-"}</td>
                  <td>{r.service ?? "-"}</td>
                  <td>{r.fix_kind ?? "-"}</td>
                  <td>{r.awaiting_approval ? <Badge tone="amber">awaiting approval</Badge> : r.decision ? <Badge tone={r.decision === "approved" ? "green" : "red"}>{r.decision}</Badge> : "-"}</td>
                  <td className="text-slate-400">{ago(r.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}
