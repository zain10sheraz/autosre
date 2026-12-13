"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Columns, Donut, Empty, GroupedBars, HBars } from "@/components/charts";
import { Card, Stat } from "@/components/ui";
import { Benchmark, Stats, api } from "@/lib/api";

const pct = (p: [number, number]) => (p[1] ? Math.round((100 * p[0]) / p[1]) : null);
const dur = (s: number | null) => (s === null ? "n/a" : s < 90 ? `${Math.round(s)} s` : `${(s / 60).toFixed(1)} min`);
const entries = (o: Record<string, number>) =>
  Object.entries(o).sort((a, b) => b[1] - a[1]).map(([label, value]) => ({ label, value }));

export default function Overview() {
  const [stats, setStats] = useState<Stats | null>(null);
  const [bench, setBench] = useState<Benchmark | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const load = () => api<Stats>("/stats").then((s) => { setStats(s); setError(""); }).catch((e) => setError(String(e.message ?? e)));
    load();
    const t = setInterval(load, 10000);
    api<Benchmark>("/benchmark").then(setBench).catch(() => undefined);
    return () => clearInterval(t);
  }, []);

  const b = bench?.summary;
  const cond = [
    { key: "llm_only", name: "LLM only", tone: "indigo" as const },
    { key: "hybrid", name: "Hybrid (ML + LLM)", tone: "blue" as const },
    { key: "hybrid_memory", name: "Hybrid + memory", tone: "green" as const },
  ].filter((c) => b?.[c.key]);
  const metric = (label: string, f: "rca_top1" | "fix_correct" | "resolved") => ({
    label, values: cond.map((c) => (b ? pct(b[c.key][f]) : null)),
  });

  return (
    <>
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-slate-900">Overview</h1>
        <p className="mt-1 text-sm text-slate-500">What AutoSRE has handled, how busy it is right now, and how well it performs on the benchmark.</p>
      </div>
      {error && <p role="alert" className="rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700 ring-1 ring-red-600/20">{error}</p>}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Incidents analysed" value={stats ? String(stats.total) : "…"} />
        <Stat label="Pull requests opened" value={stats ? String(stats.prs_opened) : "…"} />
        <Stat label="Median investigation" value={stats ? dur(stats.median_run_seconds) : "…"} hint="alert to diagnosis, fix and postmortem" />
        <Stat label="LLM tokens used" value={stats ? stats.tokens.toLocaleString() : "…"} hint={stats ? `$${stats.cost_usd.toFixed(2)} (free-tier models)` : undefined} />
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <Card title="Incidents per day (last 14 days)">
            {stats && stats.total > 0 ? <Columns data={stats.per_day.map((d) => ({ label: d.date, value: d.count }))} /> : <Empty>No incidents yet.</Empty>}
          </Card>
        </div>
        <Card title="Live load">
          {stats ? (
            <div className="space-y-4">
              <HBars data={[{ label: "Investigations running or queued", value: stats.load.active }]} max={6} />
              <HBars data={[{ label: "People watching live traces", value: stats.load.streams, hint: `of ${stats.load.stream_capacity}` }]} max={stats.load.stream_capacity} tone="indigo" />
              <p className="text-xs text-slate-500">One investigation runs at a time; others wait in a short queue instead of failing.</p>
            </div>
          ) : <Empty>Loading…</Empty>}
        </Card>
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <Card title="Outcome">
          {stats && stats.total > 0 ? <Donut data={entries(stats.by_status)} /> : <Empty>No data yet.</Empty>}
        </Card>
        <Card title="Root cause by service">
          {stats && Object.keys(stats.by_service).length ? <HBars data={entries(stats.by_service)} /> : <Empty>No diagnoses yet.</Empty>}
        </Card>
        <Card title="Fix proposed">
          {stats && Object.keys(stats.by_fix_kind).length ? <HBars data={entries(stats.by_fix_kind)} tone="indigo" /> : <Empty>No fixes yet.</Empty>}
        </Card>
      </div>

      <Card
        title="Benchmark: AutoSRE-Bench (43 scenarios)"
        right={<Link href="/dashboard/benchmark" className="text-sm font-medium text-brand-600 hover:underline">Full report →</Link>}
      >
        {cond.length ? (
          <>
            <GroupedBars series={cond.map((c) => ({ name: c.name, tone: c.tone }))}
              groups={[metric("Root-cause service correct", "rca_top1"), metric("Correct fix ready", "fix_correct"), metric("Auto-resolved (no human needed)", "resolved")]} />
            <p className="mt-5 rounded-lg bg-slate-50 p-3 text-xs leading-relaxed text-slate-600">
              Read with care: 43 scenarios, so differences under about 15 points are noise. In this run the LLM-only agent found the root-cause service more often than the hybrid, and the hybrid
              was safer on healthy systems. The numbers are published as measured, not tuned.
            </p>
          </>
        ) : <Empty>No benchmark results yet. Run <code className="font-mono">make bench</code>.</Empty>}
      </Card>
    </>
  );
}
