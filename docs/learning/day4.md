# Day 4 — Explain it in an interview: Chaos engine

**What we built.** A chaos engine that injects six failures (memory leak, bad config, DB pool exhaustion, slow query, buggy commit, dependency latency), each with one command to inject and one to revert, and writes a ground-truth JSON per run (type, service, root cause, fix class, inject/revert times, deploy ref). This is the labelled data source for the dataset (Day 5), the ML models (Days 6-7) and the benchmark (Day 11).

**Why this design.**
- *Faults are real artifacts, not flags.* Code failures are git commits in a production checkout (bind-mounted into the containers) so the Investigator gets a real `git diff` and the Fixer a real `git revert`. Config failures change deploy-time env; the migration failure drops a real Postgres index. A "toggle" would make the agents' job unrealistic.
- *Three mechanisms (patch/env/sql), six failures from config.* Adding a failure is a YAML entry, not new code.
- *Ground truth is separate from evidence.* `truth.json` is only for scoring. The deploy log says "inventory v1.4.0: request audit trail", never "chaos".
- *Fidelity fixes found by running it:* hard memory limits need `memswap_limit` (otherwise the container swaps instead of being OOMKilled); a pool-exhaustion fault needs an app that really holds a connection across downstream calls; 20 load users saturate this 3-core VM, so the default is 10.

**Trade-off.** Realism vs speed: a bad release is a bind-mounted git commit plus a ~3 s restart, not an image rebuild and redeploy. That makes hundreds of labelled runs feasible on a laptop, but skips the build and deploy pipeline a real incident would involve.

**Q: How do you know your labels are correct?** Each injector returns a deploy ref, the injection time is stamped after the fault is live, and every type was run against the live stack and checked in Prometheus/logs (e.g. OOMKilled event for the leak, `ZeroDivisionError` traceback for the buggy commit, `password authentication failed` for bad config). Revert is verified to restore the exact baseline.

**Q: Why include a silent failure like slow_query?** Static thresholds miss it: p50 of the history route rose 5x (22 to 115 ms) but overall p95 stayed under 1 s and no alert fired. It shows why an ML anomaly detector on per-route metrics beats fixed alerts, and it is the case the hybrid design is meant to win.
