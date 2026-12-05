# Day 2 — Explain it in an interview: ShopLite

**What we built.** Three FastAPI microservices (orders, inventory, payments) that form the system AutoSRE later monitors and repairs. An order flows orders → inventory (reserve) → payments (charge); if payment fails, orders calls inventory to release stock (a saga-style compensation). Each service exposes `/health` and `/metrics`, writes JSON logs, and propagates OpenTelemetry trace context.

**Why this design.** AutoSRE needs a realistic victim with real failure modes. Every knob chaos will turn is an env var or a real code path: DB pool size, downstream timeout, the `ix_orders_customer_id` index, payment config. A shared `shoplite_common` library gives all services identical observability, so ML features look the same everywhere. `downstream_requests_total{service,target}` gives dependency-graph edges for the RCA ranker on Day 7.

**Trade-off.** Sync SQLAlchemy + threadpool instead of async: simpler, and pool exhaustion behaves the way real services do, but fewer concurrent requests per container. A shared Postgres with one schema per service is lighter on 8 GB RAM than three databases, but weaker isolation than a real deployment.

**Q: Why compensate instead of a distributed transaction?** Services own separate data stores; 2PC across HTTP services is impractical. We reserve first, charge second, and release on failure, and make `release` and `charge` idempotent so retries are safe.

**Q: How do you stop two buyers overselling the last item?** The stock check and decrement are one conditional `UPDATE ... WHERE stock >= qty`; the DB makes it atomic, and SKUs are processed in sorted order to avoid deadlocks.
