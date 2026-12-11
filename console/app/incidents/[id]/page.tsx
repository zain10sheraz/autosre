"use client";
import { use, useCallback, useEffect, useState } from "react";
import { Badge, Card, btn, statusTone } from "@/components/ui";
import { API, Incident, TraceEvent, api } from "@/lib/api";

export default function IncidentPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [inc, setInc] = useState<Incident | null>(null);
  const [trace, setTrace] = useState<TraceEvent[]>([]);
  const [error, setError] = useState("");
  const [reviewer, setReviewer] = useState("");
  const [comment, setComment] = useState("");
  const [acting, setActing] = useState(false);

  const load = useCallback(() => {
    api<Incident>(`/incidents/${id}`).then((r) => { setInc(r); setError(""); }).catch((e) => setError(String(e)));
  }, [id]);

  useEffect(() => {
    load();
    // Live agent trace: the API streams each node/LLM/tool event as it happens (SSE).
    const es = new EventSource(`${API}/incidents/${id}/events`);
    es.addEventListener("trace", (e) => setTrace((t) => [...t, JSON.parse((e as MessageEvent).data)]));
    es.addEventListener("status", load);
    es.addEventListener("done", () => { es.close(); load(); });
    es.onerror = () => es.close();
    return () => es.close();
  }, [id, load]);

  async function decide(kind: "approve" | "reject") {
    if (!reviewer.trim()) { setError("Type your name as the reviewer first."); return; }
    setActing(true);
    try {
      await api(`/incidents/${id}/${kind}`, {
        method: "POST", auth: true, body: JSON.stringify({ reviewer: reviewer.trim(), comment }),
      });
      load();
    } catch (e) {
      setError(String(e));
    } finally {
      setActing(false);
    }
  }

  const s = inc?.state;
  const awaiting = !!inc && inc.run_status === "done" && !inc.approval?.ok && inc.approval?.decision !== "rejected" &&
    !!s?.fix && (s.status === "needs_approval" || s.status === "fix_ready");
  return (
    <>
      <div className="flex items-center gap-3">
        <h1 className="text-xl font-semibold">{id}</h1>
        {inc && <Badge tone={statusTone(inc.run_status === "done" ? s?.status : inc.run_status)}>{inc.run_status === "done" ? s?.status : inc.run_status}</Badge>}
        {s && <span className="text-sm text-slate-400">{s.usage.llm_calls} LLM calls, {s.usage.prompt_tokens + s.usage.completion_tokens} tokens</span>}
      </div>
      {error && <p className="text-sm text-red-400">{error}</p>}
      {inc?.error && <p className="text-sm text-red-400">Run failed: {inc.error}</p>}

      <Card title="Live agent trace" right={<span className="text-xs text-slate-500">{trace.length} events</span>}>
        <ol className="max-h-80 space-y-1 overflow-auto font-mono text-xs">
          {trace.map((t, i) => (
            <li key={i} className={t.error ? "text-red-400" : "text-slate-300"}>
              <span className="text-slate-500">{new Date(t.started_at * 1000).toLocaleTimeString()} </span>
              <Badge tone={t.kind === "node" ? "blue" : t.kind === "tool" ? "amber" : "gray"}>{t.kind}</Badge>{" "}
              <b>{t.name}</b> <span className="text-slate-500">{t.duration_ms} ms{t.model ? ` · ${t.model}` : ""}</span>
              {t.output && <div className="ml-4 truncate text-slate-500">{t.output.slice(0, 160)}</div>}
            </li>
          ))}
          {trace.length === 0 && <li className="text-slate-500">waiting for events…</li>}
        </ol>
      </Card>

      {s?.diagnosis && (
        <Card title="Diagnosis">
          <p className="mb-2"><b>{s.diagnosis.root_cause_service}</b> — {s.diagnosis.summary}</p>
          <p className="text-sm text-slate-300">{s.diagnosis.mechanism}</p>
          <p className="mt-2 text-xs text-slate-400">
            fix class {s.diagnosis.fix_class} · confidence {s.diagnosis.confidence} · change {s.diagnosis.suspected_change_ref ?? "-"}
          </p>
          <ul className="mt-2 list-disc pl-5 text-sm text-slate-300">
            {s.diagnosis.evidence.map((e, i) => <li key={i}>{e}</li>)}
          </ul>
        </Card>
      )}

      {s?.fix && (
        <Card title="Proposed fix">
          <p className="text-sm"><Badge tone="blue">{s.fix.plan.kind}</Badge> {s.fix.plan.description}</p>
          <p className="mt-1 text-xs text-slate-400">
            sandbox tests: {s.fix.tests ? (s.fix.tests.passed ? "passed" : "FAILED") : "not run"}
            {s.review && ` · reviewer: ${s.review.verdict}`}
          </p>
          {s.review?.findings.map((f, i) => (
            <p key={i} className="text-xs text-slate-400">{f.passed ? "✓" : "✗"} {f.rule}: {f.detail}</p>
          ))}
          {s.fix.diff && <pre className="mt-3 max-h-72 overflow-auto rounded bg-slate-950 p-3 text-xs">{s.fix.diff}</pre>}
          {s.pr && <p className="mt-2 text-sm">{s.pr.opened ? <a className="text-sky-400 underline" href={s.pr.url ?? "#"}>{s.pr.url}</a> : `PR not opened: ${s.pr.reason}`}</p>}
        </Card>
      )}

      {awaiting && (
        <Card title="Human approval">
          <div className="flex flex-wrap gap-2">
            <input value={reviewer} onChange={(e) => setReviewer(e.target.value)} placeholder="Your name" className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-sm" />
            <input value={comment} onChange={(e) => setComment(e.target.value)} placeholder="Comment" className="flex-1 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-sm" />
            <button disabled={acting} onClick={() => decide("approve")} className={`${btn} bg-emerald-600 hover:bg-emerald-500`}>Approve</button>
            <button disabled={acting} onClick={() => decide("reject")} className={`${btn} bg-red-600 hover:bg-red-500`}>Reject</button>
          </div>
          <p className="mt-2 text-xs text-slate-500">Approving runs exactly one audited action: publish the tested branch as a PR, restart an allow-listed service, or record a plan for a human. It never merges.</p>
        </Card>
      )}
      {inc?.approval && (
        <Card title="Decision">
          <p className="text-sm"><Badge tone={inc.approval.decision === "approved" ? "green" : "red"}>{inc.approval.decision}</Badge> by {inc.approval.reviewer}{inc.approval.comment && ` — ${inc.approval.comment}`}</p>
          {inc.approval.outcome && <p className="mt-1 text-sm text-slate-300">{inc.approval.outcome}</p>}
        </Card>
      )}

      {s?.postmortem && (
        <Card title="Postmortem"><pre className="whitespace-pre-wrap text-sm text-slate-200">{s.postmortem}</pre></Card>
      )}
      {inc && inc.audit.length > 0 && (
        <Card title="Audit trail">
          <ul className="text-xs text-slate-400">
            {inc.audit.map((a, i) => <li key={i}>{new Date(a.ts * 1000).toLocaleString()} · {a.actor} · {a.action} {a.detail}</li>)}
          </ul>
        </Card>
      )}
    </>
  );
}
