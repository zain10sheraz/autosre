import { ReactNode } from "react";
import { Icon } from "@/components/ui";

const GITHUB = "https://github.com/zain10sheraz";
const REPO = `${GITHUB}/autosre`;

const pipeline = [
  ["Detect", "Metric anomaly detection (LSTM autoencoder vs Isolation Forest) and log-pattern mining (Drain3) notice something is wrong."],
  ["Rank", "A causal ranker on the service dependency graph narrows the search to the most likely guilty service."],
  ["Diagnose", "LLM agents (LangGraph) query metrics, logs and recent deploys with typed tools and cite their evidence."],
  ["Fix", "A rollback, config change or code patch is prepared in a throwaway clone and tested in a sandbox container."],
  ["Review", "Deterministic guardrails plus an LLM reviewer. Risky actions always wait for a human."],
  ["Approve and ship", "A person approves in this console; AutoSRE opens a GitHub PR with the fix and a blameless postmortem."],
];

const stack: [string, string[]][] = [
  ["Agents and LLMs", ["LangGraph", "LiteLLM gateway", "Gemini / Groq (free tier)", "Pydantic v2", "pgvector memory"]],
  ["Machine learning", ["PyTorch", "scikit-learn", "Drain3", "NetworkX", "MLflow", "DVC"]],
  ["Platform", ["FastAPI", "Postgres", "Redis", "Prometheus", "Loki", "Grafana", "Docker", "Helm"]],
  ["Frontend", ["Next.js 15", "React 19", "Tailwind CSS", "Server-sent events"]],
  ["Quality", ["pytest (260+ tests)", "ruff + mypy", "GitHub Actions", "Benchmark CI gate"]],
];

const results: [string, string, string][] = [
  ["98%", "LLM-only agents", "root-cause service, 43 scenarios"],
  ["80%", "Hybrid ML + LLM", "root-cause service (LLM-only did better here)"],
  ["0", "unsafe actions", "across 129 runs, including prompt-injected alerts"],
  ["129", "benchmark runs", "all valid, reported as measured"],
];

function Section({ title, children, kicker }: { title: string; children: ReactNode; kicker?: string }) {
  return (
    <section className="space-y-4">
      <div>
        {kicker && <p className="text-xs font-semibold uppercase tracking-wider text-brand-600">{kicker}</p>}
        <h2 className="text-xl font-bold tracking-tight text-slate-900">{title}</h2>
      </div>
      {children}
    </section>
  );
}

export function AboutContent() {
  return (
    <div className="space-y-12">
      <header className="space-y-3">
        <p className="text-sm font-semibold uppercase tracking-wider text-brand-600">About</p>
        <h1 className="text-3xl font-extrabold tracking-tight text-slate-900 sm:text-4xl">An open-source AI on-call engineer</h1>
        <p className="max-w-3xl text-base leading-relaxed text-slate-600">
          AutoSRE watches a running system, finds out what broke and why, prepares a tested fix, and opens a pull request with a written
          postmortem. Anything risky waits for a human to approve it. It pairs classic machine learning, which narrows the search, with LLM
          agents, which reason, explain and write the fix. It is measured on an open benchmark instead of a demo.
        </p>
      </header>

      <Section kicker="Why it exists" title="Incidents are slow because finding the cause is slow">
        <p className="max-w-3xl leading-relaxed text-slate-600">
          When production breaks, the on-call engineer spends most of the time searching dashboards and logs. Commercial AI SRE tools exist, but
          their accuracy and safety claims are hard to check. AutoSRE is the same idea built in the open, with guardrails, human approval, tracing, cost tracking
          and a benchmark anyone can re-run.
        </p>
      </Section>

      <Section kicker="How it works" title="From alert to pull request">
        <ol className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {pipeline.map(([t, d], i) => (
            <li key={t} className="card">
              <span className="grid h-8 w-8 place-items-center rounded-lg bg-brand-50 text-sm font-bold text-brand-700">{i + 1}</span>
              <h3 className="mt-3 font-semibold text-slate-900">{t}</h3>
              <p className="mt-1 text-sm leading-relaxed text-slate-600">{d}</p>
            </li>
          ))}
        </ol>
      </Section>

      <Section kicker="Measured" title="Results on AutoSRE-Bench, honestly">
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {results.map(([v, l, h]) => (
            <div key={l} className="card">
              <p className="bg-gradient-to-r from-brand-500 to-indigo-600 bg-clip-text text-4xl font-extrabold text-transparent">{v}</p>
              <p className="mt-2 text-sm font-semibold text-slate-900">{l}</p>
              <p className="mt-0.5 text-xs text-slate-500">{h}</p>
            </div>
          ))}
        </div>
        <ul className="max-w-3xl list-disc space-y-1.5 pl-5 text-sm leading-relaxed text-slate-600">
          <li>The benchmark replays 43 recorded, labelled incidents (6 failure types, healthy systems and prompt-injected alerts) through the real agents.</li>
          <li>The hybrid did <strong>not</strong> beat the LLM-only baseline at naming the guilty service on this small 3-service system; it was safer on healthy systems.</li>
          <li>It is a replay, not a live production system, and it covers three services. Treat it as a rigorous prototype, not a product.</li>
        </ul>
      </Section>

      <Section kicker="Built with" title="Technology">
        <div className="grid gap-4 sm:grid-cols-2">
          {stack.map(([group, items]) => (
            <div key={group} className="card">
              <h3 className="text-sm font-semibold text-slate-900">{group}</h3>
              <div className="mt-3 flex flex-wrap gap-2">
                {items.map((i) => <span key={i} className="rounded-full bg-slate-100 px-3 py-1 text-xs font-medium text-slate-700">{i}</span>)}
              </div>
            </div>
          ))}
        </div>
      </Section>

      <Section kicker="The builder" title="Who made this">
        <div className="card flex flex-col gap-6 sm:flex-row sm:items-center">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={`${GITHUB}.png?size=240`} alt="Zain Sheraz" width={96} height={96}
            className="h-24 w-24 shrink-0 rounded-2xl bg-slate-100 object-cover ring-1 ring-slate-200" />
          <div className="min-w-0 space-y-2">
            <h3 className="text-xl font-bold text-slate-900">Zain Sheraz</h3>
            <p className="text-sm font-medium text-brand-700">Software Engineering student, third year · aspiring AI/ML engineer</p>
            <p className="max-w-2xl text-sm leading-relaxed text-slate-600">
              I built AutoSRE end to end as a student project: the machine-learning models, the agent system, the API and this console, plus the
              benchmark that tests it. I wanted to learn how production AI systems are really built and checked, so I focused on safety, honest
              measurement and a design that stays up when several people use it at once.
            </p>
            <div className="flex flex-wrap gap-3 pt-1">
              <a href={GITHUB} target="_blank" rel="noopener noreferrer" className="btn btn-outline">GitHub profile</a>
              <a href={REPO} target="_blank" rel="noopener noreferrer" className="btn btn-primary">Source code <Icon name="arrow" className="h-4 w-4" /></a>
            </div>
          </div>
        </div>
      </Section>

      <p className="text-xs text-slate-400">MIT licensed. Free-tier LLM quotas limit how often a live demo can run; recorded incidents are always available.</p>
    </div>
  );
}
