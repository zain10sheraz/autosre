# AutoSRE architecture

## Incident flow

1. **Chaos engine** injects one of 6 labelled failures into **ShopLite** and writes ground truth.
2. **Observability** (Prometheus, Loki, OpenTelemetry) collects metrics, logs and traces.
3. **ML layer** scores anomalies, mines new log patterns, and ranks root-cause candidates on the service dependency graph, weighted by recent deploys.
4. **Agents** (LangGraph):
   - Triage — severity and affected services
   - Investigator — calls tools, consults incident memory, writes a root-cause hypothesis with evidence
   - Fixer — rollback, config change or code patch, tested in a sandbox container
   - Reviewer — guardrails; risky actions go to a human
5. **Output** — a GitHub PR on the `shoplite` repo + a postmortem saved to incident memory (pgvector).

All LLM calls go through the **gateway** (LiteLLM): per-task routing, fallback on HTTP 429, Redis cache, cost and latency in Langfuse.

## Key design decisions

See `docs/decisions/`. One short ADR per decision that a reviewer might question.

## Resource budget (8 GB laptop)

| Container | Memory limit |
| --- | --- |
| postgres | 384 MB |
| redis | 128 MB |
| prometheus | 256 MB |
| loki | 256 MB |
| grafana | 192 MB |
| each ShopLite service | 128–256 MB |
