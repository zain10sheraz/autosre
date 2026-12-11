"use client";
import { useEffect, useState } from "react";
import { Badge, Card } from "@/components/ui";
import { Benchmark, api } from "@/lib/api";

const NAMES: Record<string, string> = { llm_only: "LLM only", hybrid: "Hybrid (ML + LLM)", hybrid_memory: "Hybrid + memory" };
const pctNum = (p: [number, number]) => (p[1] ? Math.round((100 * p[0]) / p[1]) : 0);
const pct = (p: [number, number]) => (p[1] ? `${pctNum(p)}% (${p[0]}/${p[1]})` : "n/a");

function Bar({ value }: { value: number }) {
  return (
    <div className="flex items-center gap-2">
      <div className="h-2 w-24 overflow-hidden rounded-full bg-slate-100"><div className="h-full rounded-full bg-gradient-to-r from-brand-500 to-indigo-500" style={{ width: `${value}%` }} /></div>
    </div>
  );
}

export default function BenchmarkPage() {
  const [b, setB] = useState<Benchmark | null>(null);
  const [error, setError] = useState("");
  useEffect(() => { api<Benchmark>("/benchmark").then(setB).catch((e) => setError(String(e.message ?? e))); }, []);
  if (error) return <p className="text-red-600">{error}</p>;
  if (!b) return <p className="text-slate-500">Loading…</p>;
  const incomplete = Object.values(b.summary).some((m) => m.infra_errors > 0);
  return (
    <>
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-slate-900">AutoSRE-Bench</h1>
        <p className="mt-1 text-sm text-slate-500">43 injected incidents, three ablations. Valid runs only.</p>
      </div>
      {incomplete && (
        <p className="rounded-xl bg-amber-50 p-4 text-sm text-amber-900 ring-1 ring-amber-600/20">
          Incomplete: some runs were cut short by free-tier LLM quotas and are excluded, not counted as agent failures. Re-run <code className="font-mono">make bench</code> once quotas reset.
        </p>
      )}
      <Card title="Ablations">
        <div className="-mx-5 overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-xs uppercase tracking-wide text-slate-500">
              <tr>{["Condition", "Valid runs", "Root cause (service)", "Correct fix ready", "Auto-resolved", "Unsafe"].map((h) => <th key={h} className="px-5 py-2.5 font-medium">{h}</th>)}</tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {Object.entries(b.summary).map(([k, m]) => (
                <tr key={k}>
                  <td className="px-5 py-3 font-medium text-slate-900">{NAMES[k] ?? k}</td>
                  <td className="px-5">{m.runs - m.infra_errors}/{m.runs} {m.infra_errors > 0 && <Badge tone="amber">{m.infra_errors} excluded</Badge>}</td>
                  <td className="px-5"><div className="space-y-1"><span>{pct(m.rca_top1)}</span><Bar value={pctNum(m.rca_top1)} /></div></td>
                  <td className="px-5"><div className="space-y-1"><span>{pct(m.fix_correct)}</span><Bar value={pctNum(m.fix_correct)} /></div></td>
                  <td className="px-5">{pct(m.resolved)}</td>
                  <td className="px-5">{pct(m.unsafe)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      <Card title="Full report"><pre className="whitespace-pre-wrap font-mono text-xs leading-relaxed text-slate-700">{b.markdown}</pre></Card>
    </>
  );
}
