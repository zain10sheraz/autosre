"""Thin HTTP clients for Prometheus and Loki (the two places the raw data lives)."""

from __future__ import annotations

import math
from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class Series:
    labels: dict[str, str]
    points: list[tuple[float, float]]  # (unix seconds, value); NaN for gaps


@dataclass(frozen=True)
class LogLine:
    ts_ns: int
    service: str
    level: str
    line: str


class PromClient:
    def __init__(self, base_url: str, http: httpx.Client | None = None) -> None:
        self.base = base_url.rstrip("/")
        self.http = http or httpx.Client(timeout=30)

    def query_range(self, expr: str, start: float, end: float, step: int) -> list[Series]:
        resp = self.http.get(
            f"{self.base}/api/v1/query_range",
            params={"query": expr, "start": start, "end": end, "step": step},
        )
        resp.raise_for_status()
        body = resp.json()
        if body["status"] != "success":
            raise RuntimeError(f"prometheus error for {expr!r}: {body}")
        return [
            Series(r["metric"], [(float(t), _to_float(v)) for t, v in r["values"]])
            for r in body["data"]["result"]
        ]

    def instant(self, expr: str) -> float | None:
        resp = self.http.get(f"{self.base}/api/v1/query", params={"query": expr})
        resp.raise_for_status()
        result = resp.json()["data"]["result"]
        if not result:
            return None
        value = _to_float(result[0]["value"][1])
        return None if math.isnan(value) else value


class LokiClient:
    def __init__(self, base_url: str, http: httpx.Client | None = None) -> None:
        self.base = base_url.rstrip("/")
        self.http = http or httpx.Client(timeout=30)

    def query_range(
        self, query: str, start_s: float, end_s: float, limit: int = 5000
    ) -> list[LogLine]:
        resp = self.http.get(
            f"{self.base}/loki/api/v1/query_range",
            params={
                "query": query,
                "start": int(start_s * 1e9),
                "end": int(end_s * 1e9),
                "limit": limit,
                "direction": "forward",
            },
        )
        resp.raise_for_status()
        lines: list[LogLine] = []
        for stream in resp.json()["data"]["result"]:
            labels = stream["stream"]
            for ts, line in stream["values"]:
                lines.append(
                    LogLine(int(ts), labels.get("service", ""), labels.get("level", ""), line)
                )
        return sorted(lines, key=lambda x: x.ts_ns)

    def paged(
        self, query: str, start_s: float, end_s: float, page_s: int, limit: int
    ) -> list[LogLine]:
        """Walk the range in slices; a slice that fills Loki's per-query limit is split in half
        (an error burst can write thousands of traceback lines per second)."""
        out: list[LogLine] = []
        cursor = start_s
        while cursor < end_s:
            upper = min(cursor + page_s, end_s)
            out.extend(self._fetch(query, cursor, upper, limit))
            cursor = upper
        return out

    def _fetch(self, query: str, start_s: float, end_s: float, limit: int) -> list[LogLine]:
        page = self.query_range(query, start_s, end_s, limit)
        if len(page) < limit:
            return page
        if end_s - start_s < 0.5:
            raise RuntimeError(f"more than {limit} log lines in under 0.5 s; raise the limit")
        mid = (start_s + end_s) / 2
        return self._fetch(query, start_s, mid, limit) + self._fetch(query, mid, end_s, limit)


def _to_float(raw: str) -> float:
    return float(raw)  # Prometheus renders gaps as "NaN" and infinities as "+Inf"
