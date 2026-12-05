# AutoSRE

**An open-source multi-agent AI SRE that detects, diagnoses and fixes production incidents — then opens the pull request.**

> Status: 🚧 in active development (14-day build, 6–19 Dec 2026). Benchmark results land on Day 11.

AutoSRE pairs classic ML (anomaly detection, causal root-cause ranking on a service dependency graph) with LLM agents (Triage → Investigator → Fixer → Reviewer), and proves it on **AutoSRE-Bench**, an open benchmark of labelled, injected production incidents.

## Why

When production breaks, engineers spend hours correlating logs, metrics and recent deploys. AutoSRE turns a page into a reviewed PR and a written postmortem in minutes — and publishes the numbers to show how well it works.

## Architecture

```
Chaos engine ──▶ ShopLite (orders · payments · inventory) ──▶ Observability (Prometheus · Loki · OTel)
                                                                        │
                                                                        ▼
                                                     ML layer (anomalies · log patterns · root-cause rank)
                                                                        │
                                                                        ▼
            ┌──────────────── Agent layer (LangGraph) ─────────────────────────────┐
            │  Triage ──▶ Investigator ──▶ Fixer (sandbox) ──▶ Reviewer (guardrails) │
            └──────────────────────────────────────────────────────────────────────┘
                 ▲ LLM gateway (Gemini · Groq · cache · cost)      │
                                                                   ▼
                                          Human approval ──▶ GitHub PR + postmortem
```

## Benchmark (coming Day 11)

| Variant | RCA top-1 | Resolution rate | MTTR | Cost / incident |
| --- | --- | --- | --- | --- |
| LLM-only | – | – | – | – |
| ML-only | – | – | – | – |
| Hybrid | – | – | – | – |
| Hybrid + memory | – | – | – | – |

## Quick start

Requirements: Docker, [uv](https://docs.astral.sh/uv/), make. Runs on an 8 GB laptop.

```bash
cp .env.example .env        # add GEMINI_API_KEY and GROQ_API_KEY
make install                # uv sync + pre-commit hooks
make up                     # core services: Postgres (pgvector) + Redis
make llm-ping               # checks every LLM route in configs/llm.yaml
make up-obs                 # Prometheus + Loki + Grafana (http://localhost:3000)
make test
```

## Repo layout

| Folder | What lives there |
| --- | --- |
| `gateway/` | LLM gateway: routing, fallback on rate limits, Redis cache, cost logging |
| `victim-app/` | ShopLite microservices we break and heal |
| `chaos/` | Failure injectors + ground-truth labels |
| `observability/` | Prometheus, Loki, Grafana config |
| `ml/` | Anomaly detection, log mining, root-cause ranking, model serving |
| `agents/` | LangGraph agents, tools, prompts, guardrails, memory |
| `api/`, `console/` | Control-plane API and Next.js incident console |
| `bench/` | AutoSRE-Bench scenarios, runner, scorer, results |
| `deploy/` | Helm charts and k3d config |
| `docs/` | Architecture, decision records, daily log |

## Tech

Python 3.12 · FastAPI · LangGraph · LiteLLM · PyTorch · scikit-learn · MLflow · DVC · Postgres/pgvector · Redis · Prometheus · Loki · Grafana · OpenTelemetry · Docker · k3d · Helm · GitHub Actions · Next.js

## License

MIT
