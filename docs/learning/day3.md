# Day 3 — Explain it in an interview: Observability

**What we built.** Prometheus scrapes the three ShopLite services every 5 s, with recording rules (request rate, 5xx ratio, p95 latency, dependency-edge failure ratio) and five alert rules. Grafana Alloy ships container logs to Loki, labelled by `service` and `level`; `trace_id` stays inside the JSON line. Three Grafana dashboards (golden signals, per service, database/pool) are generated from code and provisioned automatically.

**Why this design.**
- *Recording rules* compute expensive queries once; dashboards, alerts and later the ML features all read the same series, so they can never disagree.
- *Low-cardinality log labels*: Loki indexes only labels. High-cardinality values like `trace_id` would explode the index, so they stay in the line and are filtered at query time (`| json | trace_id="..."`).
- *Dashboards as code* (`build_dashboards.py`): one place defines thresholds, so "red" means the same thing on every panel.
- *Short `for:` windows* (10–15 s): AutoSRE must notice an incident in under a minute; a production team would use longer windows to avoid flapping.

**Trade-off.** No Alertmanager: Prometheus evaluates alerts and the agents read them via its API. That saves ~50 MB RAM on an 8 GB laptop but gives no grouping, silencing or paging. Short alert windows also trade noise for speed.

**Q: How do the golden signals map to what you built?** Latency (p95 histogram), traffic (request rate), errors (5xx ratio), saturation (DB pool utilisation and in-flight requests).

**Q: Why did `ServiceDown` fire on healthy services during testing?** The Docker VM was starved (Docker Desktop's built-in Kubernetes was consuming its 4.3 GB), so `/metrics` scrapes exceeded the 5 s timeout and `up` flipped to 0. Alerts based on `up` measure "could not scrape", not "is broken". After freeing the VM, a clean run showed no false positives. Lesson: monitor the monitor's own scrape durations, and never trust results from an overloaded host.
