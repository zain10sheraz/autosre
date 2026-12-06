"""RED metrics (rate, errors, duration) plus downstream-call and DB-pool metrics."""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    ProcessCollector,
    generate_latest,
)
from sqlalchemy import Engine

log = logging.getLogger("shoplite.http")

SKIP_PATHS = {"/metrics", "/health"}
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)


class Metrics:
    """One registry per app so tests can build many apps in one process."""

    def __init__(self, service: str) -> None:
        self.service = service
        self.registry = CollectorRegistry()
        # process_resident_memory_bytes, process_cpu_seconds_total, open fds: leak/CPU signals
        ProcessCollector(registry=self.registry)
        self.requests = Counter(
            "http_requests_total",
            "HTTP requests handled",
            ["service", "method", "route", "status"],
            registry=self.registry,
        )
        self.duration = Histogram(
            "http_request_duration_seconds",
            "HTTP request latency",
            ["service", "method", "route"],
            buckets=BUCKETS,
            registry=self.registry,
        )
        self.in_flight = Gauge(
            "http_requests_in_flight", "Requests in progress", ["service"], registry=self.registry
        )
        self.downstream = Counter(
            "downstream_requests_total",
            "Calls this service made to another service (dependency edges)",
            ["service", "target", "status"],
            registry=self.registry,
        )
        self.downstream_duration = Histogram(
            "downstream_request_duration_seconds",
            "Latency of calls to another service",
            ["service", "target"],
            buckets=BUCKETS,
            registry=self.registry,
        )
        self.orders = Counter(
            "business_orders_total", "Orders by final status", ["status"], registry=self.registry
        )
        self.db_pool_checked_out = Gauge(
            "db_pool_connections_checked_out",
            "DB connections currently in use",
            ["service"],
            registry=self.registry,
        )
        self.db_pool_size = Gauge(
            "db_pool_size", "Configured DB pool size", ["service"], registry=self.registry
        )

    def watch_pool(self, engine: Engine) -> None:
        """Expose connection-pool usage (the signal for the pool-exhaustion incident)."""
        pool = engine.pool
        self.db_pool_checked_out.labels(self.service).set_function(
            lambda: getattr(pool, "checkedout", lambda: 0)()
        )
        self.db_pool_size.labels(self.service).set_function(
            lambda: getattr(pool, "size", lambda: 0)()
        )


def install(app: FastAPI, metrics: Metrics) -> None:
    @app.middleware("http")
    async def red_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.url.path in SKIP_PATHS:
            return await call_next(request)
        start = time.perf_counter()
        metrics.in_flight.labels(metrics.service).inc()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            elapsed = time.perf_counter() - start
            metrics.in_flight.labels(metrics.service).dec()
            route_obj = request.scope.get("route")
            route = getattr(route_obj, "path", "unmatched")
            metrics.requests.labels(metrics.service, request.method, route, str(status)).inc()
            metrics.duration.labels(metrics.service, request.method, route).observe(elapsed)
            log.info(
                "request",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "route": route,
                    "status": status,
                    "duration_ms": round(elapsed * 1000, 2),
                },
            )

    @app.get("/metrics", include_in_schema=False)
    def metrics_endpoint() -> Response:
        return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)
