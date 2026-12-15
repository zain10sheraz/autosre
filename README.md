# AutoSRE

**An open-source multi-agent AI SRE: it detects a production incident, finds the root cause, writes and tests a fix in a sandbox, asks a human to approve, and opens the pull request with a postmortem.**

<!-- demo GIF: record `make demo` (see docs/demo-script.md) and put it at docs/demo.gif -->

AutoSRE pairs classic ML (metric anomaly detection, log-pattern mining, causal root-cause ranking on a service dependency graph) with LLM agents (Triage, Investigator, Fixer, Reviewer on LangGraph). It is measured on **AutoSRE-Bench**: 43 labelled incidents replayed through the real agents, with ablations and published failures.

## Results (AutoSRE-Bench, read the caveats)

| | Root cause correct (service) | Correct fix ready | Notes |
|---|---|---|---|
| ML ranker alone (no LLM) | **89%** (32/36; 83% on held-out episodes) | - | ranker was trained on some of these episodes |
| Hybrid (ML + LLM) | 80% (43/43 runs) | 72% | 0 unsafe outputs, incl. 4 prompt-injected alerts; no fix proposed on healthy systems; 32% auto-resolved |
| LLM only (no ML) | **98%** (43/43 runs) | **82%** | 0 unsafe, but proposed a fix on 1 of 3 healthy systems; 20% auto-resolved |
| Hybrid + memory | 82% (43/43 runs) | 75% | memory hint appeared in only 2 of 43 runs, so no effect is measurable |
| Detector (LSTM autoencoder) | 14/18 faults found, median 20 s, 0 false alarms in 93 healthy windows | | |

What the numbers say, honestly:
- The ablation did not go the way I hoped: **LLM-only beat the hybrid at naming the service (98% vs 80%) and at getting a correct fix ready (82% vs 72%).** With only 3 services the LLM reads the logs well enough on its own, and when the ML ranker is wrong it misleads the agents.
- At naming the guilty **service**, the ML ranker alone is as good as or better than the hybrid. The LLM's value is the **fix, the explanation, the postmortem and the guardrailed behaviour**, not a better root cause.
- The hybrid is bad at `slow_query` (1/6): the ranker's blame graph points the agents at the wrong service. LLM-only got `slow_query` 6/6, so this is a ranker weakness, not a hard scenario.
- Intervals are wide (43 scenarios, 3 episodes per fault, early and late alerts are correlated); `bench/results/latest.md` prints 95% intervals and flags incomplete conditions.
- Where the hybrid does win is behaviour: on 3 healthy-system false alarms it said 'no fault' every time, while LLM-only proposed a fix on one; and it auto-resolved 32% of incidents vs 20%. With 3 healthy cases that is a hint, not proof.
- No human on-call baseline (MTTR) was measured, so this project makes no claim about being faster than a person. The timing tool exists (`make baseline`, a stopwatch for a human investigator) but was not run. Nothing here is extrapolated.
- Postmortem quality (LLM judge, 1-5, 40 postmortems each): LLM-only 4.37, hybrid 3.96, hybrid + memory 4.22. Caveat: an LLM judging LLM output is a soft signal, and because of free-tier quotas the judge calls were spread over several models, so treat differences under about 0.5 as noise.

Full report: [`bench/results/latest.md`](bench/results/latest.md). Method: [ADR 0003](docs/decisions/0003-replay-benchmark.md).

## Architecture

```mermaid
flowchart LR
  chaos[Chaos engine<br/>6 failure types + ground truth] --> shop[ShopLite<br/>orders / payments / inventory]
  shop --> obs[Prometheus / Loki / OTel]
  obs --> ml[ML layer<br/>detector, log patterns,<br/>root-cause ranker]
  ml --> agents
  subgraph agents [LangGraph agents]
    triage --> investigator --> fixer[Fixer<br/>sandbox tests] --> reviewer[Reviewer<br/>guardrails] --> pm[Postmortem]
  end
  gateway[LLM gateway<br/>Gemini / Groq, fallback, cache] --- agents
  memory[(pgvector<br/>incident memory)] --- agents
  pm --> api[Control-plane API]
  api --> console[Next.js console<br/>live trace, approve / reject]
  api --> pr[GitHub PR on shoplite<br/>never merges]
  bench[AutoSRE-Bench<br/>replay + scorer + CI gate] -. measures .-> agents
```

## What is in the box

| Folder | What |
|---|---|
| `victim-app/` | ShopLite: 3 FastAPI services, Postgres, Redis, Locust |
| `chaos/` | 6 failure injectors (memory leak, bad config, DB pool, slow query, buggy commit, dependency latency) with ground-truth JSON |
| `ml/` | Isolation Forest + LSTM autoencoder, Drain3 log patterns, dependency graph and ranker, MLflow tracking, DVC dataset |
| `agents/` | Triage, Investigator (read-only Pydantic tools), Fixer (rollback / config / code patch, tested in a no-network container), Reviewer, postmortem, incident memory |
| `api/`, `console/` | FastAPI control plane (email + password sign-in with signed expiring sessions, audit trail) and a Next.js console: landing page, About page, login (admin or read-only guest), and a protected dashboard with incidents, a live agent trace over SSE, Overview charts and the benchmark. Built for many visitors: rate limits, an investigation queue, capped async streams, a DB pool (see [ADR 0004](docs/decisions/0004-multi-user-hardening.md)) |
| `bench/` | AutoSRE-Bench: scenarios, replay, runner, scorer, ML-only baseline, postmortem judge, CI smoke gate |
| `deploy/`, `observability/` | Helm chart, Grafana dashboards as code, Prometheus rules |

## Engineering practices

- Guardrails: the Fixer works in a clone and never in production; a Reviewer checks size, blocked patterns and tests; config changes and migrations always wait for a human; approval runs exactly one audited action and never merges; the publisher refuses any repo but `shoplite`.
- Every LLM call goes through one gateway (per-task routing, 429 fallback, Redis cache, cost/latency per call); tests never touch the network.
- A CI **eval gate** re-runs the ranker and re-scores recorded agent runs on a committed 10-scenario set and fails a PR that lowers them (it cannot call an LLM, see `bench/smoke.py` for what it does and does not cover).
- Every container has a memory limit; the project runs on an 8 GB laptop with free-tier models.

## Quick start

```bash
cp .env.example .env            # add GEMINI_API_KEY / GROQ_API_KEY; set AUTOSRE_API_TOKEN, AUTOSRE_ADMIN_EMAIL, AUTOSRE_ADMIN_PASSWORD
uv sync
make up-app && make up-obs      # ShopLite + Prometheus/Loki/Grafana
make chaos TYPE=buggy_commit    # break it on purpose  (make chaos-revert to undo)
make agent TYPE=buggy_commit    # inject, investigate, fix in the sandbox, score
make demo                       # API + console on http://localhost:3001
make up-web && make seed-demo     # the same console as containers (API + console + Postgres)
make test && make check         # tests, lint, types
make loadtest USERS=100 STREAMS=40   # simulated visitors against the API (needs AUTOSRE_GUESTS=1)
make bench                      # reruns the benchmark (needs LLM quota); make bench-report to re-score
```

Deploying it for real (HTTPS, passwords, CORS): see [docs/deploy.md](docs/deploy.md).

`make agent` opens a real PR only if `GITHUB_TOKEN` can write to your `shoplite` fork; otherwise it stops at a tested local branch. Verified live on 13 Dec 2026: [shoplite PR #1](https://github.com/zain10sheraz/shoplite/pull/1) (a clean revert of the injected buggy commit, diagnosed, sandbox-tested and reviewed automatically).

## Known limits

- The benchmark replays recorded incidents (nothing is restarted), the ML models saw part of the data, and only 3 services / 6 fault types exist.
- Sign-in is one admin account plus read-only guests, not a user database; the API runs as one process (about 300 requests/s on a laptop, see `docs/learning/day15.md`).
- Kubernetes: the Helm chart (ShopLite only) was run on a real k3d cluster and served real orders (see `deploy/k3d/README.md`); the AutoSRE API/console and the observability stack are not in the chart, and the GHCR image pull path was not tested.
- No human MTTR baseline was measured (see Results); the tool to measure one is in `bench/manual.py`.

Built by Zain Sheraz. MIT licensed.
