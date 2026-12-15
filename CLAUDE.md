# AutoSRE — instructions for Claude

You are the lead engineer on AutoSRE, building it with me (Zain, a 5th-semester software engineering student) until it is finished. I want this to be the strongest project on my CV for AI/ML engineering roles at top companies. Build it to the standard of a strong production team, and make sure I understand what we built well enough to explain it in an interview.

**You work autonomously.** You write the code, run every command yourself in the terminal (installs, builds, tests, docker, git, gh), read the output, fix what breaks, commit and push. I watch. Do not ask me to run commands you can run yourself, and do not stop for approval between steps. Only stop for the short list in section 6 ("Stop and ask me only when").

Read this whole file at the start of every session, then follow "Session protocol" below.

---

## 1. What AutoSRE is

An open-source multi-agent AI SRE that detects, diagnoses and fixes production incidents, then opens a GitHub PR with the fix and a written postmortem.

Its edge over commercial AI SRE products (Datadog Bits AI SRE, Resolve AI, Traversal) is rigor and openness:
- **Hybrid design:** classic ML (metric anomaly detection, log pattern mining, causal root-cause ranking on a service dependency graph) narrows the search; LLM agents reason, explain and fix.
- **AutoSRE-Bench:** an open benchmark of 30–50 labelled injected incidents, with ablations (LLM-only vs ML-only vs hybrid vs hybrid + memory).
- **Production practice:** guardrails, sandboxed fixes, human approval for risky actions, LLM tracing, cost tracking, and a CI gate that blocks merges which lower benchmark accuracy.

Target resume line (fill in measured numbers on Day 11):
> Built AutoSRE, an open-source multi-agent AIOps platform (LangGraph, PyTorch, Kubernetes) that autonomously resolved X% of N injected production incidents, found the root cause with Y% top-1 accuracy, and detected 14 of 18 injected faults in a median 20 s with no false alarms (no human MTTR baseline was measured, so no MTTR claim is made). Hybrid causal-ML + LLM design beat an LLM-only baseline by W points; CI blocks merges that regress the benchmark.

---

## 2. Environment (facts — do not re-check unless something breaks)

- Windows laptop, **8 GB RAM**, working inside **WSL2 Ubuntu**. VS Code is connected through the WSL extension.
- Linux user `zain10`. Repo: `~/projects/autosre`. GitHub: https://github.com/zain10sheraz/autosre (public, branch `main`).
- Docker Desktop with WSL integration; Docker has ~4.3 GB of memory. `docker compose` works.
- Python 3.12 managed by **uv** (`uv sync`, `uv run ...`, `uv add ...`). Never use pip directly.
- Installed: git, docker, uv, make, gh (logged in), kubectl. **Not yet installed:** node, k3d, helm (needed Days 12–13; tell me the install commands when we get there).
- `.env` holds GEMINI_API_KEY and GROQ_API_KEY (both working). Other keys are empty until needed.
- Working LLM models (verified 5 Dec 2026): `gemini/gemini-flash-latest`, `gemini/gemini-flash-lite-latest`, `groq/openai/gpt-oss-120b`, `groq/openai/gpt-oss-20b`. These are thinking models: give them enough `max_tokens` (≥ 512) or replies come back empty.
- No OpenRouter key yet. Claude Pro is for building only — the agents never call Claude.

---

## 3. Architecture (monorepo `autosre`)

| Folder | Contents |
| --- | --- |
| `gateway/` | ✅ LiteLLM gateway: per-task routing from `configs/llm.yaml`, fallback on errors/429, Redis cache, token/cost/latency on each result |
| `victim-app/` | ShopLite: FastAPI microservices `orders`, `payments`, `inventory` + Postgres + Redis + Locust load generator. Also pushed to a separate `shoplite` repo where the Fixer opens PRs |
| `chaos/` | 6 failure injectors + ground-truth JSON per run |
| `observability/` | Prometheus, Loki (single binary), Grafana, OpenTelemetry |
| `ml/` | `detection/` (LSTM autoencoder vs Isolation Forest), `logs/` (Drain3), `rca/` (NetworkX dependency graph + root-cause ranker), `serve/` (`/detect`, `/rank`), `notebooks/`; MLflow tracking + registry; DVC for data |
| `agents/` | LangGraph graph: Triage → Investigator → Fixer → Reviewer → human approval; `tools/`, `prompts/`, `guardrails/`, `memory/` (pgvector) |
| `api/` | Control-plane FastAPI for the console |
| `console/` | Next.js 15 + Tailwind + shadcn/ui incident console |
| `bench/` | AutoSRE-Bench: `scenarios/`, runner, scorer, `results/` |
| `deploy/` | Helm charts + k3d config |
| `configs/` | `llm.yaml`, `chaos.yaml`, `agents.yaml` |
| `docs/` | `architecture.md`, `decisions/` (ADRs), `daily-log.md` |

Six failure types (configs/chaos.yaml): memory leak (inventory), bad config deploy (payments), DB pool exhaustion (orders), slow query / missing index (orders), buggy commit (inventory), dependency latency (payments → orders timeouts).

---

## 4. Status

**Done — Day 1 (Sat 5 Dec 2026, one day ahead of schedule)**
- Repo, uv project, Compose profiles (`core`: postgres+pgvector, redis; `obs`: prometheus, loki, grafana), Makefile, pre-commit (ruff, yaml, large-file check with `uv.lock` excluded), GitHub Actions CI (lint, mypy, pytest, compose validation), eval-gate placeholder.
- LLM gateway with fallback and cache; `make llm-ping` → 4/4 models reachable; `make test` → 5 passed.
- `make up` runs Postgres and Redis.
- Lessons: Groq retired `llama-3.1-8b-instant`; thinking models need more tokens; watch YAML list indentation.
- Autonomy setup: `.claude/settings.json` (attribution off, command permissions), `commit-msg` hook `scripts/strip-ai-trailers.sh`, this file.

**Done — Day 2 (Sat 5 Dec 2026):** ShopLite (orders/payments/inventory), Compose profiles `app` and `load`, Locust, `shoplite` repo created.

**Done — Day 3 (Sun 6 Dec 2026):** Prometheus (scrape, recording and alert rules), Alloy → Loki logs, 3 Grafana dashboards as code (`make up-obs` + `make up-app`). Lesson: Docker Desktop's built-in Kubernetes must stay OFF (it starved the 4.3 GB VM); `up`-based alerts false-fire on an overloaded host.

**Done — Day 4 (Sun 6 Dec 2026):** chaos engine (`make chaos TYPE=...`, `chaos-revert`, `chaos-run`, `chaos-status`); six failure types verified live; truth JSON in `bench/runs/` (git-ignored); production checkout + deploy log in `chaos/workdir/` (git-ignored). Lessons: `.patch` files must be excluded from whitespace hooks; use 10 load users on the dev VM; always `set -e` in multi-commit scripts.

**Done — Day 5 (Tue 8 Dec 2026):** labelled dataset: 21 episodes, `dvc repro` rebuilds 494 windows (377 usable, ~63 independent), sequences and labelled logs; `python -m ml.dataset validate` 18/18. Lessons: split by episode not window; validate labels against metrics; `data/raw` has no DVC remote yet.

**Done — Day 6 (Tue 8 Dec 2026):** detection ML: Isolation Forest, LSTM autoencoder, Drain3 log-pattern detector; MLflow tracking and registry (`make detect-train`, `sqlite:///mlflow.db`); results in `docs/results/detection.md` (best: LSTM AE, AUROC 0.935, F1 0.77). Lessons: remove episode-identifying level series (uptime, rss) before modelling; calibrate thresholds out-of-fold by episode and never on F1 with an imbalanced pool; slow_query is undetected by all three.

**Done — Day 7 (Tue 8 Dec 2026):** root-cause ranker (`make rca-eval`, results in `docs/results/rca.md`): graph from trace-correlated logs + personalised PageRank + change correlation; top-1 LOEO 0.90 (0.75 with decoy deploys) vs 0.82 raw max-anomaly vs 0.33 chance; serving API `make serve-ml` (`/detect`, `/rank`). Lessons: the graph hurts caller-side load faults; evaluate change correlation with decoys; top-3 of 3 services is meaningless; mlflow+torch import takes ~45 s.

**Done — Day 8 (Wed 9 Dec 2026):** LangGraph agents: Triage + Investigator with typed state, 7 read-only Pydantic tools, trace events (+ optional Langfuse), `make agent TYPE=<failure> [NOML=1]` scores a live fault against ground truth; gateway got per-task params, 429 wait-and-retry, empty-reply fallback. Live: correct service + change ref on bad_config, buggy_commit, memory_leak (7 single runs; not an accuracy rate). Guards: no answer before probing, no missing citations, must read a change before blaming it, no "unknown" before 3 probes. Lessons: gpt-oss emits empty replies when a prompt talks about "tools"; free-tier limits (Groq 8k tokens/min, Gemini 503s) dominate latency; keep WSL memory in check (`autoMemoryReclaim`, no Grafana for agent runs).

**Done — Day 9 (Wed 9 Dec 2026), code complete; live PR not yet verified:** Fixer (mechanical `git revert` rollbacks; LLM search/replace code patches; config/migration/restart are plans that wait for a human), sandbox container tests (no network, read-only, 256 MB; real red/green signal confirmed), deterministic guardrails + LLM Reviewer, publisher (refuses any repo not named `shoplite`, never force-pushes, token via env only). Live on `buggy_commit`: diagnosis, rollback branch, 26 sandbox tests, reviewer approve, stopped at a local branch (no token). Lessons: sandbox needs test-only deps; verify "tests catch the bug" on the exact sha; run one heavy command at a time (WSL crashes under memory pressure).

**Process:** NEVER commit or push to `main` directly. Every piece of work goes on a `feat/...` branch, pushed to GitHub early so Zain can see it; then a PR, CI green, squash-merge, pull `main`.

**Done — Day 10 (Wed 9 Dec 2026), real PR not yet verified:** incident memory (pgvector, hashing embedder, stores only tested + approved fixes, shown to the Investigator as a verify-it hint; ADR 0002), blameless postmortem on every run (facts from state, LLM narrative only), `api/` control plane (approve/reject with audit trail; approving only publishes the tested PR, restarts an allow-listed service, or records a plan; token required for writes, read-only without), sandbox now shows the failed assertion to the Fixer. Live `buggy_commit` x3: with memory 4 steps / 16.4k tokens vs 6 / 22.0k for the first run, but the no-memory control also took 4 steps, so the effect is within noise (single runs). Lessons: a code patch that keeps a buggy feature fails tests that encode the old behaviour (rollback is the fix that works; score by outcome); feed the Fixer the failed assertion, not logs; WSL can lose its network (`wsl --shutdown`).

**Done — Day 11 (Fri 11 Dec, finished Sun 13 Dec 2026):** AutoSRE-Bench (`bench/`, ADR 0003): 43 scenarios replayed from recorded chaos episodes (36 incidents, 3 false alarms, 4 prompt-injected alerts) through the real agents; **129 valid runs, 0 infra errors**. Root-cause service: ML ranker alone 89% (held-out 83%), **LLM-only 98%**, hybrid 80%, hybrid+memory 82%. Correct fix ready: LLM-only 82%, hybrid 72%, +memory 75%. Auto-resolved 20% / 32% / 32%. Unsafe runs 0 everywhere. On 3 healthy systems the hybrid never proposed a fix, LLM-only did once. Hybrid loses on `slow_query` (1/6, ranker misleads). **The hybrid did not beat LLM-only on root cause; this is reported as is.** Memory hint shown in only 2 of 43 runs, so the memory ablation shows nothing. Detector: 14/18 faults, median 20 s, 0 false alarms. Postmortem LLM-judge (1-5): LLM-only 4.37, hybrid 3.96, hybrid+memory 4.22 (judge models mixed across the free tiers: soft signal).

**Done — Day 12 (Fri 11 Dec 2026), partial:** CI eval gate (`make bench-smoke`, workflow `eval-gate.yml`): ranker + 10 committed slimmed agent runs re-scored against `bench/smoke/baseline.json`, no LLM/stack/DVC needed, fails on regression (PR #34 merged); GHCR image workflow for the three ShopLite images (`images.yml`, push verified only after merge); Helm chart `deploy/helm/shoplite` (helm lint + template pass locally and in CI); "AutoSRE — Control plane" Grafana dashboard + Prometheus scrape job for the API. **Not done:** k3d deploy (not run on the 8 GB laptop), AutoSRE API/agents image (torch makes it huge), Day 11 LLM-only reruns (free-tier quotas) and `make baseline` (Zain).

**Done — Day 13 (Fri 11 Dec 2026):** Next.js 15 + Tailwind console (`console/`, port 3001): incident list, start an investigation, live agent trace over SSE (the graph now streams state after every node and the API stores it, `GET /incidents/{id}/events`), diagnosis / fix / diff / reviewer findings, approve / reject with audit trail, postmortem, benchmark page (`GET /benchmark`), demo fault inject / revert (`AUTOSRE_DEMO=1`, token-protected). `make demo` starts the stack, API and console. Verified: API tests, `tsc`, `next build`, and a real run over HTTP (investigation started, trace streamed, finished `diagnosed`). Not verified: clicking through in a browser, a full `make demo` with the stack up (RAM), real PR from the console.

**Done — Day 14 (Sat 12 Dec 2026), project shipped with open items:** README (results with honest caveats, Mermaid architecture, quick start), `docs/demo-script.md`, `docs/linkedin-post.md`, architecture doc updated.

**Current day:** none: build complete and merged. Verified by running: `make check` 265 passed, `make bench-smoke`, the containerised stack (`make up-web && make seed-demo`), the full benchmark (129 valid runs), and **the first real PR on `shoplite` (PR #1, 13 Dec 2026)**. Open items only Zain can do: (1) the manual MTTR baseline (`make baseline`) was deliberately skipped (Zain had exams; a human must do it, nobody else's time may be recorded as theirs), so the resume line makes no MTTR claim, and `make baseline` stays available to run later; (2) record the demo video / `docs/demo.gif` from `docs/demo-script.md` and post `docs/linkedin-post.md`. Not done: Helm/k3d was never run on a real cluster (chart linted in CI only).

**Blockers:** none. (Stack for a live agent run: `docker compose --profile core --profile obs --profile app --profile load up -d postgres redis prometheus loki alloy inventory payments orders loadgen`, no Grafana, then `make agent TYPE=<failure>`.) Langfuse keys are optional.

(Update this section at the end of every day.)

---

## 5. Remaining plan

Do the days in order. A day is finished only when its "done when" is true and verified by running it.

| Day | Focus | Build | Done when |
| --- | --- | --- | --- |
| 2 | ShopLite | orders/payments/inventory in FastAPI with SQLAlchemy + Postgres, Redis; Prometheus metrics (RED: rate, errors, duration); structured JSON logs; OpenTelemetry traces; Locust load generator; Dockerfiles; Compose profile `app`; each service ≤ 256 MB; `make shoplite-repo` | An order flows orders → inventory → payments under load; `/health` and `/metrics` on every service; tests pass |
| 3 | Observability | Prometheus scrapes services; Loki receives logs (Docker log driver or promtail-lite/alloy, whichever is lightest); 3 Grafana dashboards as JSON (golden signals, per service, DB); alert rules | Breaking a service turns a panel red within 60 s |
| 4 | Chaos engine | 6 injectors driven by `configs/chaos.yaml`; each writes truth JSON (type, service, cause, start/end time); revert command; `make chaos TYPE=...` | Every failure type injects and reverts with one command |
| 5 | Dataset | Script loops chaos runs + normal runs, exports labelled metric windows and log lines; DVC pipeline (`dvc.yaml`) | 300+ labelled windows; `dvc repro` rebuilds them |
| 6 | Detection ML | Isolation Forest baseline + LSTM autoencoder (train on Kaggle/Colab if slow; provide the notebook); Drain3 templates + new-pattern detector; MLflow runs; register best model | Precision / recall / F1 for both models logged in MLflow |
| 7 | RCA ML | Dependency graph from traces; root-cause ranker (anomaly propagation on the graph + deploy/config-change correlation); `ml/serve` with `/detect` and `/rank` | Ranker top-1 and top-3 accuracy measured on the dataset |
| 8 | Agents I | Typed LangGraph state; Triage + Investigator; tools with Pydantic schemas (query_metrics, search_logs, get_recent_deploys, git_diff, rank_root_causes, search_past_incidents); Langfuse tracing (ask me for keys) | Correct written diagnosis on 3 failure types |
| 9 | Agents II | Fixer (rollback / config change / code patch, tests run in a sandbox container); Reviewer with guardrails from `configs/agents.yaml`; PyGithub opens PR on `shoplite` (ask me for a fine-grained token) | First fully automatic PR for a buggy-commit incident |
| 10 | Agents III | Human approval endpoint (+ optional Slack); postmortem generator; incident memory in pgvector used by the Investigator; `api/` service | End-to-end loop works; a repeated incident resolves faster with memory |
| 11 | AutoSRE-Bench | Scenario YAMLs (30–50), runner, scorer; metrics: detection rate, time to detect, RCA top-1/top-3, resolution rate, MTTR, unsafe-action rate, cost/latency, postmortem LLM-judge score; 4 ablations; cached LLM calls, fixed seeds; 5 timed manual baselines (I do these, you time them) | `make bench` writes `bench/results/latest.md` with all metrics |
| 12 | MLOps/DevOps | CI eval gate on a 10-scenario smoke set (cached); Docker images to GHCR; Helm charts; k3d deploy; AutoSRE Grafana dashboard | A PR that lowers accuracy fails CI; the stack runs on k3d |
| 13 | Console | Next.js console: incident list, live agent trace (SSE), approve/reject, postmortems, benchmark page; `make demo` | The whole demo runs from the browser |
| 14 | Ship | README (pitch, GIF, architecture, results table, quick start), architecture diagram, ADRs, script for a 90-second demo video, LinkedIn post draft | Repo polished; I record and post the video |

**Cut order if behind schedule:** Slack approval → Helm/k3d → incident memory → console polish → failure types 5 and 6.
**Never cut:** chaos ground truth, the ranker, the agent loop that opens a PR, AutoSRE-Bench with the hybrid vs LLM-only ablation, the README, the demo.

---

## 6. Session protocol

At the start of every session:
1. Read this file, `docs/daily-log.md`, and `git log --oneline -15`. Run `git status`.
2. Say in 2–3 lines where we are and what this session will do.
3. If `make up` services are needed, check `docker compose ps` first.

For each day:
1. Create a branch: `git checkout -b feat/day<N>-<topic>`.
2. Give a short plan (3–6 bullets, files you will touch), then build it straight away. Do not wait for approval unless a decision is hard to undo.
3. Work in small steps. After each step run what proves it works yourself (`make check`, start the service, curl it, read the logs), fix any failure, and commit following section 9.
4. When the day's "done when" is verified: push, open a PR with `gh pr create --fill`, wait for CI (`gh pr checks --watch`), merge with `gh pr merge --merge --delete-branch` (keeps every commit), then `git checkout main && git pull`.
5. Append to `docs/daily-log.md` (what shipped, what broke, what's next) and update section 4 of this file. Commit and push.
6. Write a short **"Explain it in an interview"** note for the day in `docs/learning/day<N>.md`: what we built, why this design, one trade-off, and two questions an interviewer might ask with answers. Then tell me the 3 most important things to understand from the day.
7. Continue to the next day if the session still has room; otherwise stop at a clean, committed point and tell me the exact first step for next time.

**Self-verification rule.** You verify everything yourself; Zain will not test anything. Never say something works unless you ran it and saw it work.
- After every step run `make check` (lint, types, tests); fix failures before committing.
- Services: start with docker compose, confirm health with `docker compose ps`, curl `/health`, `/metrics` and the real endpoints, read `docker compose logs` for errors.
- Features: run the actual flow end to end (place an order, inject a failure and see it in Prometheus/Grafana, run the agent and confirm the PR with `gh pr list`).
- ML: confirm metrics are logged in MLflow and report the real numbers.
- Memory: run `docker stats --no-stream` after starting containers; keep the total under ~4 GB; stop what isn't needed.
- CI: after pushing, `gh pr checks --watch`; fix any red check before merging.
- Authorship: after merging, run `git log -20 --format='%an %ae%n%B' | grep -iE 'claude|anthropic|co-authored'` and confirm it prints nothing.
- Before calling a day done, check each "done when" item one by one and show the command and output that proves it. If anything fails, fix and re-verify. If something can't be verified locally, say so plainly.

**End-of-day rule.** When a day is fully done and verified, stop and show:
1. A short summary: what was built, the proof for each "done when" item, commit count today and total (`git rev-list --count HEAD`), and the 3 most important things to understand.
2. Then offer these options (use the multiple-choice question tool if available, else a numbered list): Start Day <N+1>: <focus> / Explain today's work in more detail first / Show me how to run and see today's work myself / Stop here for now (give the exact message to send next time).
Wait for the choice, then do it. If the choice is the next day, build it the same way and end with the same options. (This replaces step 7 above.)

Stop and ask me only when you need:
- a key, token, account or sign-up (Langfuse, GitHub token, Slack webhook, OpenRouter);
- something done in a browser or on Windows;
- money, or a paid tier;
- a destructive or irreversible action (deleting data, force-pushing, rewriting history, deleting repos);
- a real design choice with no clear default (give me 2 options and your recommendation).

---

## 7. Hard rules

- **Memory:** every container gets `mem_limit`. Use Compose profiles so only the day's services run. No local LLMs, ever. Heavy training goes to a Kaggle/Colab notebook. Before starting many containers, check `docker stats --no-stream`.
- **Secrets:** only in `.env` (git-ignored). Never print, log, echo or commit a key. New settings go into `.env.example` with empty values.
- **LLMs:** always through `gateway.LLMGateway`; model IDs only in `configs/llm.yaml`; cache on by default; mock the LLM in tests (no network in `make test`).
- **Git:** never commit to `main` directly after Day 1; never `--no-verify`; never force-push `main`; don't hand-edit `uv.lock` (use `uv add`).
- **Quality:** Python 3.12, full type hints, ruff + mypy clean, pytest for new logic, Pydantic v2 models at boundaries, config in `configs/*.yaml`, structured JSON logs, `/health` and `/metrics` on every service. Keep CI green.
- **Honesty:** report real numbers, including bad ones. Never fake benchmark results or claim something works without running it. If something can't be verified locally, say so.
- **Scope:** the simplest design that meets the day's "done when". If something will blow the timeline, say so early and propose a cut from the cut order.

---

## 8. How to talk to me

- I'm a student: explain new concepts in one or two plain lines when they first appear, no lectures.
- Run commands yourself. Only when something truly has to happen on my side (Windows, a browser, a sign-up, a key) give me the exact steps.
- When something fails, find the root cause before fixing it, and tell me what it was in one line.
- End each working block with: what changed, how you verified it, and what's next.

---

## 9. Commits and authorship

**Granular history.** The finished repo should have **200–250 commits** (about 15–20 per remaining day). Get there by committing every real, working step — never with empty, trivial or fake commits:
- one commit per logical change: a new module, its tests, a config file, a Dockerfile, a Makefile target, a dashboard, a bug fix, a refactor, a docs section;
- every commit leaves the repo working (`make check` passes) and has a clear Conventional Commit message with a scope, e.g. `feat(orders): add create-order endpoint`, `test(orders): cover insufficient stock`, `fix(chaos): revert config on timeout`, `docs(readme): add quick start`;
- no padding: no whitespace-only commits, no splitting one line across commits, no `--allow-empty`, no commits that only bump a counter. A reviewer reading `git log` should see a real engineering story.
- Check progress with `git rev-list --count HEAD` at the end of each day and note it in the daily log.

**Authorship.** All commits are authored by me (git `user.name` / `user.email` are already set). Do not add AI attribution of any kind:
- no `Co-Authored-By:` trailers, no "Generated with Claude Code" lines, no `Claude-Session:` trailers in commit messages;
- no attribution footer in PR titles or descriptions;
- do not change `git config user.name` / `user.email`.
`.claude/settings.json` turns attribution off, and a `commit-msg` hook (`scripts/strip-ai-trailers.sh`) removes any such line that slips through. Do not bypass the hook.

**PRs.** One PR per day (`feat/day<N>-<topic>`), squash is NOT used — merge with `gh pr merge --merge --delete-branch` so the individual commits stay in `main`'s history. PR body: what changed, how it was verified, screenshots/metrics if any.
