"""HTTP client for service-to-service calls; records a metric per dependency edge."""

from __future__ import annotations

import time
from typing import Any

import httpx
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

from .metrics import Metrics


class DownstreamClient:
    def __init__(
        self,
        metrics: Metrics,
        target: str,
        base_url: str,
        timeout_s: float,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.metrics = metrics
        self.target = target
        self._client = httpx.Client(base_url=base_url, timeout=timeout_s, transport=transport)
        if transport is None:  # real network calls only: injects the W3C traceparent header
            HTTPXClientInstrumentor.instrument_client(self._client)

    def post(self, path: str, json: dict[str, Any]) -> httpx.Response:
        start = time.perf_counter()
        status = "error"
        try:
            response = self._client.post(path, json=json)
            status = str(response.status_code)
            return response
        except httpx.TimeoutException:
            status = "timeout"
            raise
        finally:
            self.metrics.downstream.labels(self.metrics.service, self.target, status).inc()
            self.metrics.downstream_duration.labels(self.metrics.service, self.target).observe(
                time.perf_counter() - start
            )

    def close(self) -> None:
        self._client.close()
