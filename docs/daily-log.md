# Daily log

One entry per evening: what shipped, what broke, what's next.

## Day 0 — Sat 5 Dec 2026
- Picked the project: AutoSRE.
- Wrote the 14-day plan and the Claude Project system prompt.
- Starter skeleton: Compose profiles, Makefile, CI, LLM gateway with fallback and cache, tests.
- Next: Day 1 — run `make up`, `make llm-ping`, push to GitHub, CI green.

## Day 2 — Sat 5 Dec 2026
- Shipped ShopLite: inventory, payments (Redis idempotency), orders (reserve → charge → compensate); shared `shoplite_common` (JSON logs with trace ids, RED metrics, OTel, DB pool gauges); Dockerfile, Compose `app` and `load` profiles; Locust; `make shoplite-repo` created https://github.com/zain10sheraz/shoplite.
- Verified: 28 tests; all services healthy in Docker; same trace_id across the three services for one order; Locust ~10 req/s, 0 failures; each service <110 MB.
- Broke: container crash because OTel's SQLAlchemy instrumentation needs `greenlet` (added); Starlette's TestClient transport clashed with OTel httpx instrumentation (instrument per client only for real transports).
- Process change: work now goes on separate topic branches, each with its own PR merged by me.
- Next: Day 3 — Prometheus scrape, Loki logs, 3 Grafana dashboards, alert rules.
