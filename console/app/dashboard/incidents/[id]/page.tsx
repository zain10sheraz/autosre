"use client";
import Link from "next/link";
import { use, useCallback, useEffect, useRef, useState } from "react";
import { Badge, Card, statusTone } from "@/components/ui";
import { API, Incident, TraceEvent, api, getSession, getToken, isGuest } from "@/lib/api";

export default function IncidentPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [inc, setInc] = useState<Incident | null>(null);
  const [trace, setTrace] = useState<TraceEvent[]>([]);
  const [error, setError] = useState("");
  const [comment, setComment] = useState("");
  const [acting, setActing] = useState(false);
  const finished = useRef(false); // stops the fallback polling once the run is over
  const [fallback, setFallback] = useState(false); // true once the live stream is unavailable

  const load = useCallback(() => {
    api<Incident>(`/incidents/${id}`).then((r) => { setInc(r); setError(""); }).catch((e) => setError(String(e.message ?? e)));
  }, [id]);

  useEffect(() => {
    load();
    // Live agent trace over SSE. EventSource cannot set headers, so the session goes in the query string.
    // If the stream is refused (too many viewers) or drops, fall back to polling so the page never freezes.
    let poll: ReturnType<typeof setInterval> | undefined;
    const es = new EventSource(`${API}/incidents/${id}/events?token=${encodeURIComponent(getToken())}`);
    es.addEventListener("trace", (e) => setTrace((t) => [...t, JSON.parse((e as MessageEvent).data)]));
    es.addEventListener("status", load);
    es.addEventListener("done", () => { es.close(); load(); });
    es.onerror = () => {
      es.close();
      setFallback(true);
      poll = poll ?? setInterval(() => { if (!finished.current) load(); }, 3000);
    };
    return () => { es.close(); if (poll) clearInterval(poll); };
  }, [id, load]);

  // Without the stream, the saved incident carries the trace so far (never mixed with stream events).
  useEffect(() => {
    const saved = inc?.state?.trace;
    if (fallback && saved && saved.length > trace.length) setTrace(saved);
  }, [fallback, inc, trace.length]);

  async function decide(kind: "approve" | "reject") {
    setActing(true);
    try {
      await api(`/incidents/${id}/${kind}`, { method: "POST", body: JSON.stringify({ reviewer: getSession()?.email ?? "unknown", comment }) });
      load();
    } catch (e) {
      setError(String((e as Error).message));
    } finally {
      setActing(false);
    }
  }

  const s = inc?.state;
  const awaiting = !!inc && inc.run_status === "done" && !inc.approval?.ok && inc.approval?.decision !== "rejected" &&
    !!s?.fix && (s.status === "needs_approval" || s.status === "fix_ready");
  finished.current = !!inc && (inc.run_status === "done" || inc.run_status === "failed");
  const state = inc ? (inc.run_status === "done" ? s?.status : inc.run_status) : null;
  const guest = isGuest();

  return (
    <>
      <div>
        <Link href="/dashboard" className="text-sm font-medium text-brand-600 hover:underline">← All incidents</Link>
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">{s?.alert.title ?? id}</h1>
          {state && <Badge tone={statusTone(state)}>{state}</Badge>}
        </div>
        <p className="mt-1 text-sm text-slate-500">
          <span className="font-mono">{id}</span>
          {s && ` · ${s.usage.llm_calls} LLM calls · ${s.usage.prompt_tokens + s.usage.completion_tokens} tokens`}
        </p>
      </div>
      {error && <p role="alert" className="rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700 ring-1 ring-red-600/20">{error}</p>}
      {inc?.error && <p className="rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700 ring-1 ring-red-600/20">Run failed: {inc.error}</p>}

      <div className="grid gap-6 lg:grid-cols-5">
        <div className="space-y-6 lg:col-span-3">
          {s?.diagnosis && (
            <Card title="Diagnosis" right={<Badge tone="blue">confidence {s.diagnosis.confidence}</Badge>}>
              <p className="text-base font-semibold text-slate-900">{s.diagnosis.root_cause_service}</p>
              <p className="mt-1 text-slate-700">{s.diagnosis.summary}</p>
              <p className="mt-3 text-sm leading-relaxed text-slate-600">{s.diagnosis.mechanism}</p>
              <p className="mt-3 text-xs text-slate-500">fix class <b>{s.diagnosis.fix_class}</b> · suspected change <span className="font-mono">{s.diagnosis.suspected_change_ref ?? "—"}</span></p>
              <ul className="mt-3 list-disc space-y-1 pl-5 text-sm text-slate-600">{s.diagnosis.evidence.map((e, i) => <li key={i}>{e}</li>)}</ul>
            </Card>
          )}

          {s?.fix && (
            <Card title="Proposed fix" right={s.fix.tests && <Badge tone={s.fix.tests.passed ? "green" : "red"}>sandbox tests {s.fix.tests.passed ? "passed" : "failed"}</Badge>}>
              <p className="text-sm"><Badge tone="blue">{s.fix.plan.kind}</Badge> <span className="ml-1 text-slate-700">{s.fix.plan.description}</span></p>
              {s.review && (
                <ul className="mt-3 space-y-1 text-sm">
                  {s.review.findings.map((f, i) => <li key={i} className={f.passed ? "text-slate-600" : "text-red-600"}>{f.passed ? "✓" : "✗"} <b>{f.rule}</b>: {f.detail}</li>)}
                  <li className="pt-1 text-xs text-slate-500">reviewer verdict: <b>{s.review.verdict}</b></li>
                </ul>
              )}
              {s.fix.diff && <pre className="mt-4 max-h-80 overflow-auto rounded-xl bg-slate-950 p-4 font-mono text-xs leading-relaxed text-slate-200">{s.fix.diff}</pre>}
              {s.pr && <p className="mt-3 text-sm">{s.pr.opened ? <a className="font-medium text-brand-600 underline" href={s.pr.url ?? "#"}>{s.pr.url}</a> : <span className="text-slate-500">PR not opened: {s.pr.reason}</span>}</p>}
            </Card>
          )}

          {awaiting && guest && <p className="text-sm text-slate-500">This fix is waiting for an administrator to approve it. Guests can read but not decide.</p>}
          {awaiting && !guest && (
            <Card title="Human approval">
              <div className="flex flex-wrap gap-2">
                <input className="input flex-1" value={comment} onChange={(e) => setComment(e.target.value)} placeholder="Comment (optional)" />
                <button disabled={acting} onClick={() => decide("approve")} className="btn btn-success">Approve</button>
                <button disabled={acting} onClick={() => decide("reject")} className="btn btn-danger">Reject</button>
              </div>
              <p className="mt-3 text-xs text-slate-500">Approving runs exactly one audited action: publish the tested branch as a PR, restart an allow-listed service, or record a plan for a human. It never merges. You are recorded as <b>{getSession()?.email}</b>.</p>
            </Card>
          )}
          {inc?.approval && (
            <Card title="Decision">
              <p className="text-sm"><Badge tone={inc.approval.decision === "approved" ? "green" : "red"}>{inc.approval.decision}</Badge> <span className="text-slate-600">by {inc.approval.reviewer}{inc.approval.comment && ` — ${inc.approval.comment}`}</span></p>
              {inc.approval.outcome && <p className="mt-2 text-sm text-slate-600">{inc.approval.outcome}</p>}
            </Card>
          )}
          {s?.postmortem && <Card title="Postmortem"><pre className="whitespace-pre-wrap font-sans text-sm leading-relaxed text-slate-700">{s.postmortem}</pre></Card>}
        </div>

        <div className="space-y-6 lg:col-span-2">
          <section className="overflow-hidden rounded-2xl border border-slate-800 bg-slate-950 shadow-card">
            <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
              <h2 className="text-sm font-semibold text-white">Live agent trace</h2>
              <span className="text-xs text-slate-400">{trace.length} events</span>
            </div>
            <ol className="max-h-[34rem] space-y-2.5 overflow-auto p-4 font-mono text-xs">
              {trace.map((t, i) => (
                <li key={i} className={t.error ? "text-red-400" : "text-slate-300"}>
                  <div className="flex items-center gap-2">
                    <span className={`rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${t.kind === "node" ? "bg-sky-500/20 text-sky-300" : t.kind === "tool" ? "bg-amber-500/20 text-amber-300" : "bg-slate-700 text-slate-300"}`}>{t.kind}</span>
                    <b className="text-white">{t.name}</b>
                    <span className="text-slate-500">{t.duration_ms} ms</span>
                  </div>
                  {t.output && <div className="mt-1 truncate pl-1 text-slate-500">{t.output.slice(0, 140)}</div>}
                </li>
              ))}
              {trace.length === 0 && <li className="text-slate-500">waiting for events…</li>}
            </ol>
          </section>
          {inc && inc.audit.length > 0 && (
            <Card title="Audit trail">
              <ul className="space-y-2 text-xs text-slate-600">
                {inc.audit.map((a, i) => <li key={i}><span className="text-slate-400">{new Date(a.ts * 1000).toLocaleString()}</span><br /><b>{a.actor}</b> · {a.action} {a.detail}</li>)}
              </ul>
            </Card>
          )}
        </div>
      </div>
    </>
  );
}
