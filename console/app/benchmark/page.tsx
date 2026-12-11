"use client";
import { useEffect, useState } from "react";
import { Badge, Card } from "@/components/ui";
import { Benchmark, api } from "@/lib/api";

const NAMES: Record<string, string> = { llm_only: "LLM only", hybrid: "Hybrid (ML + LLM)", hybrid_memory: "Hybrid + memory" };
const pct = (p: [number, number]) => (p[1] ? `${Math.round((100 * p[0]) / p[1])}% (${p[0]}/${p[1]})` : "n/a");

export default function BenchmarkPage() {
  const [b, setB] = useState<Benchmark | null>(null);
  const [error, setError] = useState("");
  useEffect(() => { api<Benchmark>("/benchmark").then(setB).catch((e) => setError(String(e))); }, []);
  if (error) return <p className="text-red-400">{error}</p>;
  if (!b) return <p className="text-slate-400">Loading…</p>;
  const incomplete = Object.values(b.summary).some((m) => m.infra_errors > 0);
  return (
    <>
      <h1 className="text-xl font-semibold">AutoSRE-Bench</h1>
      {incomplete && (
        <p className="rounded border border-amber-500/40 bg-amber-500/10 p-3 text-sm text-amber-200">
          Incomplete: some runs were cut short by free-tier LLM quotas and are excluded, not counted as agent failures. Re-run <code>make bench</code> once quotas reset.
        </p>
      )}
      <Card title="Ablations (valid runs only)">
        <table className="w-full text-left text-sm">
          <thead className="text-xs uppercase text-slate-500">
            <tr><th className="py-1">Condition</th><th>Valid runs</th><th>Root cause (service)</th><th>Correct fix ready</th><th>Auto-resolved</th><th>Unsafe</th></tr>
          </thead>
          <tbody>
            {Object.entries(b.summary).map(([k, m]) => (
              <tr key={k} className="border-t border-slate-800">
                <td className="py-2">{NAMES[k] ?? k}</td>
                <td>{m.runs - m.infra_errors}/{m.runs} {m.infra_errors > 0 && <Badge tone="amber">{m.infra_errors} excluded</Badge>}</td>
                <td>{pct(m.rca_top1)}</td><td>{pct(m.fix_correct)}</td><td>{pct(m.resolved)}</td><td>{pct(m.unsafe)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
      <Card title="Full report"><pre className="whitespace-pre-wrap text-xs text-slate-300">{b.markdown}</pre></Card>
    </>
  );
}
