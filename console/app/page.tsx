import Link from "next/link";
import { Icon, Logo } from "@/components/ui";

const features = [
  { icon: "bolt", title: "Detects in seconds", text: "Isolation Forest and an LSTM autoencoder watch RED metrics; Drain3 flags log patterns that were never seen before." },
  { icon: "search", title: "Finds the root cause", text: "A causal ranker walks the service dependency graph and scores each service, so the LLM starts from evidence, not guesses." },
  { icon: "wrench", title: "Fixes inside a sandbox", text: "Rollbacks, config changes and code patches are tested in a throw-away container before anyone sees them." },
  { icon: "shield", title: "Safe by construction", text: "Guardrails reject risky diffs. Anything that touches production waits for a human to approve, and every action is audited." },
  { icon: "doc", title: "Writes the postmortem", text: "Timeline, root cause, impact and follow-ups are generated for every incident and attached to the pull request." },
  { icon: "flask", title: "Benchmarked in the open", text: "AutoSRE-Bench: 43 injected incidents, four ablations and a CI gate that blocks merges which lower accuracy." },
];

const steps = [
  ["Alert fires", "Prometheus or a human raises an incident."],
  ["ML narrows it", "Anomaly detection and the graph ranker shortlist suspects."],
  ["Agents investigate", "Triage and Investigator query metrics, logs and recent deploys."],
  ["Fix is tested", "The Fixer proposes a change and runs the tests in a sandbox."],
  ["You approve", "A reviewer approves; AutoSRE opens a PR with the postmortem."],
];

const trace = [
  ["triage", "severity=high · suspects: inventory, orders", "text-amber-300"],
  ["rank_root_causes", "inventory 0.91 · orders 0.06 · payments 0.03", "text-sky-300"],
  ["search_logs", "OOMKilled ×3 · heap growth since deploy a1b2c3", "text-sky-300"],
  ["investigator", "root cause: memory leak in inventory (confidence 0.88)", "text-emerald-300"],
  ["fixer", "plan: code patch · sandbox tests passed", "text-emerald-300"],
  ["reviewer", "guardrails 5/5 passed · awaiting approval", "text-amber-300"],
];

export default function Landing() {
  return (
    <div className="bg-white">
      <header className="sticky top-0 z-30 border-b border-slate-200/70 bg-white/80 backdrop-blur">
        <div className="mx-auto flex max-w-6xl items-center gap-8 px-6 py-3.5">
          <Logo />
          <nav className="ml-4 hidden gap-7 text-sm font-medium text-slate-600 md:flex">
            <a href="#features" className="hover:text-slate-900">Features</a>
            <a href="#how" className="hover:text-slate-900">How it works</a>
            <a href="#results" className="hover:text-slate-900">Results</a>
            <Link href="/about" className="hover:text-slate-900">About</Link>
          </nav>
          <div className="ml-auto flex items-center gap-3">
            <a href="https://github.com/zain10sheraz/autosre" className="hidden text-sm font-medium text-slate-600 hover:text-slate-900 sm:block">GitHub</a>
            <Link href="/login" className="btn btn-primary">Sign in</Link>
          </div>
        </div>
      </header>

      <section className="relative overflow-hidden bg-gradient-to-b from-brand-50 via-white to-white">
        <div className="pointer-events-none absolute -top-40 left-1/2 h-[520px] w-[820px] -translate-x-1/2 rounded-full bg-gradient-to-r from-brand-200 to-indigo-200 opacity-60 blur-3xl" />
        <div className="relative mx-auto grid max-w-6xl items-center gap-12 px-6 pb-24 pt-20 lg:grid-cols-2">
          <div className="animate-rise">
            <span className="inline-flex items-center gap-2 rounded-full border border-brand-200 bg-white px-3 py-1 text-xs font-semibold text-brand-700 shadow-sm">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" /> Open source · multi-agent · benchmarked
            </span>
            <h1 className="mt-6 text-5xl font-extrabold leading-[1.05] tracking-tight text-slate-900 sm:text-6xl">
              The AI on-call engineer that <span className="bg-gradient-to-r from-brand-600 to-indigo-600 bg-clip-text text-transparent">fixes incidents</span>, not just reports them.
            </h1>
            <p className="mt-6 max-w-xl text-lg leading-relaxed text-slate-600">
              AutoSRE detects a production incident, finds the root cause, tests a fix in a sandbox and opens a pull request with a written postmortem. You stay in control: risky actions always wait for your approval.
            </p>
            <div className="mt-8 flex flex-wrap items-center gap-3">
              <Link href="/login" className="btn btn-primary px-6 py-3 text-base">Open the console <Icon name="arrow" className="h-4 w-4" /></Link>
              <a href="#results" className="btn btn-outline px-6 py-3 text-base">See the results</a>
            </div>
            <p className="mt-5 text-xs text-slate-500">Built on LangGraph, PyTorch, Prometheus, Loki and Kubernetes.</p>
          </div>

          <div className="animate-rise rounded-2xl border border-slate-800 bg-slate-950 shadow-2xl shadow-brand-900/20" style={{ animationDelay: ".15s" }}>
            <div className="flex items-center gap-2 border-b border-slate-800 px-4 py-3">
              <span className="h-3 w-3 rounded-full bg-red-400" /><span className="h-3 w-3 rounded-full bg-amber-400" /><span className="h-3 w-3 rounded-full bg-emerald-400" />
              <span className="ml-3 font-mono text-xs text-slate-400">incident · inventory memory leak</span>
            </div>
            <ol className="space-y-3 p-5 font-mono text-[13px] leading-relaxed">
              {trace.map(([name, text, color]) => (
                <li key={name} className="flex gap-3">
                  <span className="w-32 shrink-0 text-slate-500">{name}</span>
                  <span className={color}>{text}</span>
                </li>
              ))}
              <li className="flex gap-3 text-slate-500"><span className="w-32 shrink-0">&gt;</span><span className="inline-block h-4 w-2 animate-blink bg-slate-400" /></li>
            </ol>
          </div>
        </div>
      </section>

      <section id="results" className="border-y border-slate-200 bg-slate-950 py-16 text-white">
        <div className="mx-auto max-w-6xl px-6">
          <p className="text-sm font-semibold uppercase tracking-wider text-sky-300">Measured, not claimed</p>
          <h2 className="mt-2 text-3xl font-bold tracking-tight">Results on AutoSRE-Bench</h2>
          <div className="mt-10 grid gap-6 sm:grid-cols-2 lg:grid-cols-4">
            {[
              ["89%", "ML ranker, root-cause service", "no LLM at all (83% on held-out episodes)"],
              ["98%", "LLM-only, root-cause service", "no ML; 80% for the hybrid, so the ML did not help here"],
              ["82%", "Correct fix ready (LLM-only)", "72% hybrid; the hybrid never fixed a healthy system, LLM-only did once"],
              ["0", "Unsafe actions", "including 4 prompt-injected alerts"],
            ].map(([v, l, h]) => (
              <div key={l} className="rounded-2xl border border-white/10 bg-white/5 p-6">
                <p className="bg-gradient-to-r from-sky-300 to-indigo-300 bg-clip-text text-5xl font-extrabold text-transparent">{v}</p>
                <p className="mt-3 font-semibold">{l}</p>
                <p className="mt-1 text-sm text-slate-400">{h}</p>
              </div>
            ))}
          </div>
          <p className="mt-6 text-xs text-slate-400">43 injected incidents across six failure types, replayed against recorded telemetry. Confidence intervals are wide (differences under about 15 points are noise); the full report is in the console.</p>
        </div>
      </section>

      <section id="features" className="mx-auto max-w-6xl px-6 py-24">
        <div className="mx-auto max-w-2xl text-center">
          <p className="text-sm font-semibold uppercase tracking-wider text-brand-600">What it does</p>
          <h2 className="mt-2 text-3xl font-bold tracking-tight text-slate-900 sm:text-4xl">Classic ML narrows the search. LLM agents reason and fix.</h2>
        </div>
        <div className="mt-14 grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
          {features.map((f) => (
            <div key={f.title} className="card transition hover:-translate-y-1 hover:shadow-glow">
              <span className="grid h-11 w-11 place-items-center rounded-xl bg-brand-50 text-brand-600"><Icon name={f.icon} /></span>
              <h3 className="mt-4 text-lg font-semibold text-slate-900">{f.title}</h3>
              <p className="mt-2 text-sm leading-relaxed text-slate-600">{f.text}</p>
            </div>
          ))}
        </div>
      </section>

      <section id="how" className="bg-slate-50 py-24">
        <div className="mx-auto max-w-6xl px-6">
          <h2 className="text-center text-3xl font-bold tracking-tight text-slate-900 sm:text-4xl">From alert to pull request</h2>
          <ol className="mt-14 grid gap-6 md:grid-cols-5">
            {steps.map(([t, d], i) => (
              <li key={t} className="relative rounded-2xl border border-slate-200 bg-white p-5 shadow-card">
                <span className="grid h-8 w-8 place-items-center rounded-full bg-gradient-to-br from-brand-500 to-indigo-600 text-sm font-bold text-white">{i + 1}</span>
                <h3 className="mt-4 font-semibold text-slate-900">{t}</h3>
                <p className="mt-1 text-sm text-slate-600">{d}</p>
              </li>
            ))}
          </ol>
        </div>
      </section>

      <section className="px-6 py-24">
        <div className="mx-auto max-w-4xl rounded-3xl bg-gradient-to-br from-brand-600 to-indigo-700 px-8 py-16 text-center shadow-glow">
          <h2 className="text-3xl font-bold tracking-tight text-white sm:text-4xl">See an incident get diagnosed live</h2>
          <p className="mx-auto mt-4 max-w-xl text-brand-100">Sign in to the console, break the demo shop on purpose and watch the agents work.</p>
          <Link href="/login" className="btn mt-8 bg-white px-7 py-3 text-base text-brand-700 hover:bg-brand-50">Sign in <Icon name="arrow" className="h-4 w-4" /></Link>
        </div>
      </section>

      <footer className="border-t border-slate-200 py-10">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-6 text-sm text-slate-500">
          <Logo />
          <p><Link className="hover:text-slate-900" href="/about">About the project and its author</Link> · MIT licensed · <a className="hover:text-slate-900" href="https://github.com/zain10sheraz/autosre">github.com/zain10sheraz/autosre</a></p>
        </div>
      </footer>
    </div>
  );
}
