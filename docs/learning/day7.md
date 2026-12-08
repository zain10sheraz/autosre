# Day 7 — Explain it in an interview: Root-cause ranking

**What we built.** A ranker that, given an anomalous metric window, orders the services by how likely each is the root cause, and explains why (its most anomalous series and any recent deploy). Plus an ML serving API (`/detect`, `/rank`, `/health`, `/metrics`).
1. **Dependency graph from traces.** The caller's HTTP-client log line ("HTTP Request: POST http://payments:8000/charge", with `trace_id`) names the callee, so `orders -> payments` and `orders -> inventory` come straight from telemetry, with call counts. No hand-written topology.
2. **Anomaly evidence.** Each series is z-scored against its healthy baseline; a service's anomaly is the mean of its top-k series, squashed to [0, 1).
3. **Propagation.** Personalised PageRank on the caller -> callee graph: blame flows from an anomalous caller toward an anomalous dependency, and stays put when the dependencies look healthy. So `orders` showing errors because `payments` is down is explained away.
4. **Change correlation.** A deploy or config change on a service in the last 5 minutes multiplies its score (`1 + boost * strength`, decaying with age).

**Results** (`docs/results/rca.md`, `make rca-eval`; 248 anomalous windows, 18 episodes, 3 candidate services). Top-1, leave-one-episode-out: chance 0.33; raw max-anomaly 0.82; graph propagation alone 0.70; **graph + changes 0.90**; graph + changes with random decoy deploys 0.75. On the 6 held-out test episodes: 0.72 / 0.67 / 0.83 / 0.72.

**What the numbers actually say (be able to explain this).**
- The graph helps `memory_leak` (0.37 -> 0.93) but *hurts* `db_pool_exhaustion` (1.00 -> 0.26) and `slow_query` (0.69 -> 0.00). Why: when the faulty service is the *caller*, it loads its dependencies (holds connections, floods them), so the callees look anomalous and blame flows the wrong way. "Blame flows downstream" is an assumption, and it is wrong for load-driven faults.
- Changes carry most of the lift, but every fault in this dataset coincides with a deploy. Adding two random decoy deploys per window drops top-1 from 0.90 to 0.75. Production will be closer to the decoy row.
- With 3 services, top-3 is trivially 100%, so we report top-1, top-2 and MRR. A bigger topology is needed before top-3 means anything.

**Trade-off.** An interpretable, few-parameter ranker (6 tuned values, all chosen on training episodes) over a learned model: with 18 episodes a neural model would just memorise them, and an SRE (or the agent) can read why a service ranked first. The cost is that it encodes assumptions (like downstream blame) that fail on some failure types, which is exactly where the LLM agents have to reason beyond the ranker.

**Honesty notes.** The collector did not snapshot the deploy log per episode, so change events are rebuilt from the chaos engine's records using only deploy-log fields (time, service, kind, ref, summary); the failure type never reaches the ranker (a test checks this). Tuning uses training episodes only; the 6 test episodes are too few to separate methods within ~0.15, which is why we also report leave-one-episode-out.

**Q: Why PageRank rather than just picking the most anomalous service?** The most anomalous service is often a victim: when `payments` fails, `orders` also errors and can look worse. Propagation uses the call graph to discount anomalies a dependency explains. In our data it fixed the leaf-service faults (memory leak 0.37 -> 0.93) but broke caller-side faults, so we measured both instead of assuming the graph helps.

**Q: How do you stop the ranker from just learning "the service with the latest deploy"?** We can't fully, which is why the evaluation includes decoy deploys and reports the no-changes variants next to the full one. The honest answer is that change correlation is a strong prior in real incidents too (most outages follow a change), but it needs to be a multiplier on telemetry evidence, never a replacement for it.
