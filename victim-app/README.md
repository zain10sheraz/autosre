# ShopLite

Small FastAPI microservice shop used as the victim system for [AutoSRE](https://github.com/zain10sheraz/autosre).

| Service | Port | Role |
| --- | --- | --- |
| orders | 8001 | Creates orders; reserves stock, charges payment, compensates on failure |
| inventory | 8002 | Catalogue, stock, atomic reservations |
| payments | 8003 | Idempotent charges (Redis + Postgres) |

Every service exposes `/health` and `/metrics` (RED metrics), logs JSON with a `trace_id`, and
propagates OpenTelemetry context. Configuration comes from environment variables
(see `common/shoplite_common/settings.py`).

```bash
docker build --build-arg SERVICE=orders -t shoplite-orders .
```

Tests: `pytest tests` (needs `common/` on `PYTHONPATH`). Load: `loadgen/locustfile.py`.
