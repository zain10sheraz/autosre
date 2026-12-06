# chaos

Injects six realistic failures into ShopLite and records ground truth for each run.

```bash
make chaos TYPE=memory_leak     # inject and leave running (also: bad_config, db_pool_exhaustion,
                                #   slow_query, buggy_commit, dependency_latency)
make chaos-status               # active run + recent runs
make chaos-revert               # undo the active failure
make chaos-run TYPE=slow_query DURATION=120   # inject, hold under load, revert
```

How it works (details in `docs/learning/day4.md`):
- `configs/chaos.yaml` defines each failure: target service, root cause, fix class, mechanism.
- **patch**: a real git commit lands in `chaos/workdir/shoplite` (bind-mounted into the containers via `docker-compose.chaos.yml`), the service restarts; revert is a real `git revert`.
- **env**: a deploy-time knob changes in `chaos/workdir/chaos.env` and the service is recreated.
- **sql**: a migration runs against Postgres (`slow_query` seeds 500k orders, drops an index).
- Every run writes `bench/runs/<run_id>/truth.json`; every change is appended to `chaos/workdir/deploys.jsonl`, the audit trail agents read. Agents never see `truth.json`.
