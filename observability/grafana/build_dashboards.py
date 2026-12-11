"""Generate the Grafana dashboards as JSON: python observability/grafana/build_dashboards.py

Keeping panels in code keeps thresholds and datasources consistent across dashboards.
Red means "act now" everywhere: error ratio >= 5%, p95 >= 1 s, a service down, pool >= 80%.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

OUT = Path(__file__).parent / "dashboards"
PROM = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}
SERVICES = "orders|payments|inventory"


def thresholds(*steps: tuple[str, float | None]) -> dict[str, Any]:
    return {
        "mode": "absolute",
        "steps": [{"color": color, "value": value} for color, value in steps],
    }


OK_WARN_BAD = lambda warn, bad: thresholds(("green", None), ("orange", warn), ("red", bad))  # noqa: E731
UP_DOWN = thresholds(("red", None), ("green", 1))  # value 0 = down


class Builder:
    def __init__(self, uid: str, title: str, variables: list[dict[str, Any]] | None = None):
        self.uid, self.title, self.panels = uid, title, []
        self.variables = variables or []
        self._id = 0

    def _base(self, kind: str, title: str, pos: tuple[int, int, int, int], ds: dict) -> dict:
        self._id += 1
        x, y, w, h = pos
        return {
            "id": self._id,
            "type": kind,
            "title": title,
            "datasource": ds,
            "gridPos": {"x": x, "y": y, "w": w, "h": h},
        }

    def stat(self, title, expr, pos, unit="short", steps=None, legend="{{service}}", text="value"):
        p = self._base("stat", title, pos, PROM)
        p["targets"] = [{"expr": expr, "legendFormat": legend, "refId": "A", "instant": True}]
        p["fieldConfig"] = {
            "defaults": {
                "unit": unit,
                "thresholds": steps or thresholds(("green", None)),
                "color": {"mode": "thresholds"},
                "mappings": [],
            },
            "overrides": [],
        }
        p["options"] = {
            "colorMode": "background",
            "graphMode": "none",
            "textMode": text,
            "reduceOptions": {"calcs": ["lastNotNull"]},
        }
        self.panels.append(p)

    def series(self, title, targets, pos, unit="short", steps=None, stack=False):
        p = self._base("timeseries", title, pos, PROM)
        p["targets"] = [
            {"expr": e, "legendFormat": lg, "refId": chr(65 + i)}
            for i, (e, lg) in enumerate(targets)
        ]
        custom: dict[str, Any] = {"lineWidth": 2, "fillOpacity": 10, "showPoints": "never"}
        if stack:
            custom["stacking"] = {"mode": "normal"}
        if steps:
            custom["thresholdsStyle"] = {"mode": "line"}
        p["fieldConfig"] = {
            "defaults": {
                "unit": unit,
                "custom": custom,
                "thresholds": steps or thresholds(("green", None)),
            },
            "overrides": [],
        }
        p["options"] = {"legend": {"displayMode": "list", "placement": "bottom"}}
        self.panels.append(p)

    def logs(self, title, expr, pos):
        p = self._base("logs", title, pos, LOKI)
        p["targets"] = [{"expr": expr, "refId": "A"}]
        p["options"] = {"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending"}
        self.panels.append(p)

    def row(self, title, y):
        p = self._base("row", title, (0, y, 24, 1), PROM)
        p["collapsed"] = False
        p["panels"] = []
        self.panels.append(p)

    def write(self) -> None:
        dash = {
            "uid": self.uid,
            "title": self.title,
            "tags": ["autosre"],
            "schemaVersion": 39,
            "version": 1,
            "refresh": "5s",
            "time": {"from": "now-15m", "to": "now"},
            "timezone": "browser",
            "templating": {"list": self.variables},
            "panels": self.panels,
        }
        OUT.mkdir(exist_ok=True)
        (OUT / f"{self.uid}.json").write_text(json.dumps(dash, indent=2) + "\n")


def golden_signals() -> None:
    d = Builder("golden-signals", "ShopLite — Golden Signals")
    d.row("Is anything on fire?", 0)
    d.stat("Service up", f'up{{job=~"{SERVICES}"}}', (0, 1, 8, 4), steps=UP_DOWN, legend="{{job}}")
    d.stat(
        "Error ratio (5xx)",
        "service:http_errors:ratio30s",
        (8, 1, 8, 4),
        unit="percentunit",
        steps=OK_WARN_BAD(0.01, 0.05),
    )
    d.stat(
        "p95 latency",
        "service:http_latency_seconds:p95_30s",
        (16, 1, 8, 4),
        unit="s",
        steps=OK_WARN_BAD(0.5, 1),
    )
    d.stat(
        "Firing alerts",
        'count(ALERTS{alertstate="firing"}) or vector(0)',
        (0, 5, 6, 3),
        steps=thresholds(("green", None), ("red", 1)),
        legend="alerts",
    )
    d.row("Traffic, errors, latency, saturation", 8)
    d.series(
        "Request rate", [("service:http_requests:rate30s", "{{service}}")], (0, 9, 12, 8), "reqps"
    )
    d.series(
        "Error ratio",
        [("service:http_errors:ratio30s", "{{service}}")],
        (12, 9, 12, 8),
        "percentunit",
        OK_WARN_BAD(0.01, 0.05),
    )
    d.series(
        "p95 latency",
        [("service:http_latency_seconds:p95_30s", "{{service}}")],
        (0, 17, 12, 8),
        "s",
        OK_WARN_BAD(0.5, 1),
    )
    d.series(
        "Dependency-edge failure ratio",
        [("edge:downstream_errors:ratio30s", "{{service}} → {{target}}")],
        (12, 17, 12, 8),
        "percentunit",
        OK_WARN_BAD(0.05, 0.1),
    )
    d.series(
        "Orders by outcome",
        [("sum by (status) (rate(business_orders_total[30s]))", "{{status}}")],
        (0, 25, 12, 8),
        "ops",
        stack=True,
    )
    d.series(
        "Alerts firing over time",
        [('sum by (alertname) (ALERTS{alertstate="firing"})', "{{alertname}}")],
        (12, 25, 12, 8),
    )
    d.write()


def service_detail() -> None:
    var = {
        "name": "service",
        "type": "query",
        "datasource": PROM,
        "query": {"query": "label_values(http_requests_total, service)", "refId": "v"},
        "refresh": 2,
        "current": {"text": "orders", "value": "orders"},
        "includeAll": False,
    }
    d = Builder("service-detail", "ShopLite — Per Service", [var])
    s = '{service="$service"}'
    d.stat("Up", 'up{job="$service"}', (0, 0, 4, 4), steps=UP_DOWN, legend="{{job}}")
    d.stat(
        "Requests/s",
        f"sum(rate(http_requests_total{s}[30s]))",
        (4, 0, 5, 4),
        unit="reqps",
        legend="rate",
    )
    d.stat(
        "Error ratio",
        f'sum(rate(http_requests_total{{service="$service",status=~"5.."}}[30s]))'
        f" / clamp_min(sum(rate(http_requests_total{s}[30s])), 0.001)",
        (9, 0, 5, 4),
        unit="percentunit",
        steps=OK_WARN_BAD(0.01, 0.05),
        legend="5xx",
    )
    d.stat(
        "p95 latency",
        f"histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{s}[30s])))",
        (14, 0, 5, 4),
        unit="s",
        steps=OK_WARN_BAD(0.5, 1),
        legend="p95",
    )
    d.stat(
        "In flight",
        f"http_requests_in_flight{s}",
        (19, 0, 5, 4),
        steps=OK_WARN_BAD(20, 40),
        legend="now",
    )
    d.series(
        "Requests/s by route",
        [(f"sum by (route) (rate(http_requests_total{s}[30s]))", "{{route}}")],
        (0, 4, 12, 8),
        "reqps",
    )
    d.series(
        "Responses by status",
        [(f"sum by (status) (rate(http_requests_total{s}[30s]))", "{{status}}")],
        (12, 4, 12, 8),
        "reqps",
        stack=True,
    )
    d.series(
        "Latency p50 / p95 / p99",
        [
            (
                f"histogram_quantile({q}, sum by (le) (rate(http_request_duration_seconds_bucket{s}[30s])))",
                f"p{int(q * 100)}",
            )
            for q in (0.5, 0.95, 0.99)
        ],
        (0, 12, 12, 8),
        "s",
        OK_WARN_BAD(0.5, 1),
    )
    d.series(
        "p95 latency by route",
        [
            (
                f"histogram_quantile(0.95, sum by (le, route) (rate(http_request_duration_seconds_bucket{s}[30s])))",
                "{{route}}",
            )
        ],
        (12, 12, 12, 8),
        "s",
        OK_WARN_BAD(0.5, 1),
    )
    d.series(
        "Calls to dependencies (by target, status)",
        [
            (
                'sum by (target, status) (rate(downstream_requests_total{service="$service"}[30s]))',
                "{{target}} {{status}}",
            )
        ],
        (0, 20, 12, 8),
        "reqps",
    )
    d.series(
        "Dependency latency p95",
        [
            (
                'histogram_quantile(0.95, sum by (le, target) (rate(downstream_request_duration_seconds_bucket{service="$service"}[30s])))',
                "{{target}}",
            )
        ],
        (12, 20, 12, 8),
        "s",
        OK_WARN_BAD(0.5, 1),
    )
    d.logs(
        "Recent errors and warnings", '{service="$service", level=~"WARNING|ERROR"}', (0, 28, 24, 8)
    )
    d.logs("All logs", '{service="$service"}', (0, 36, 24, 10))
    d.write()


def database() -> None:
    d = Builder("database", "ShopLite — Database & Pools")
    d.stat(
        "Pool utilisation",
        "db_pool_connections_checked_out / db_pool_size",
        (0, 0, 12, 4),
        unit="percentunit",
        steps=OK_WARN_BAD(0.5, 0.8),
    )
    d.stat(
        "Connections in use",
        "db_pool_connections_checked_out",
        (12, 0, 12, 4),
        steps=OK_WARN_BAD(5, 8),
    )
    d.series(
        "Pool connections checked out vs size",
        [
            ("db_pool_connections_checked_out", "{{service}} in use"),
            ("db_pool_size", "{{service}} size"),
        ],
        (0, 4, 12, 8),
    )
    d.series(
        "Pool utilisation over time",
        [("db_pool_connections_checked_out / db_pool_size", "{{service}}")],
        (12, 4, 12, 8),
        "percentunit",
        OK_WARN_BAD(0.5, 0.8),
    )
    d.series(
        "DB-backed routes p95 (order lookup by customer is the index-sensitive one)",
        [
            (
                'histogram_quantile(0.95, sum by (le, service, route) (rate(http_request_duration_seconds_bucket{route=~"/orders|/reserve|/charge|/items.*"}[30s])))',
                "{{service}} {{route}}",
            )
        ],
        (0, 12, 24, 8),
        "s",
        OK_WARN_BAD(0.5, 1),
    )
    d.series(
        "5xx by route (pool exhaustion shows up as 500/504 on DB routes)",
        [
            (
                'sum by (service, route) (rate(http_requests_total{status=~"5.."}[30s]))',
                "{{service}} {{route}}",
            )
        ],
        (0, 20, 12, 8),
        "reqps",
    )
    d.logs(
        "DB / pool errors in logs",
        '{service=~"orders|payments|inventory"} |~ "(?i)(pool|timeout|psycopg|sqlalchemy|database)"',
        (12, 20, 12, 8),
    )
    d.write()


def autosre() -> None:
    """The control plane itself: incidents it finished, human decisions, API health."""
    d = Builder("autosre", "AutoSRE \u2014 Control plane")
    d.stat("Investigations finished", "sum(autosre_incidents_total)", (0, 0, 6, 4), legend="all")
    d.stat(
        "Fixes ready for a human or PR",
        'sum(autosre_incidents_total{status=~"fix_ready|needs_approval|pr_opened"})',
        (6, 0, 6, 4),
        legend="fix ready",
    )
    d.stat(
        "Inconclusive or failed",
        'sum(autosre_incidents_total{status=~"inconclusive|fix_failed"})',
        (12, 0, 6, 4),
        steps=OK_WARN_BAD(1, 3),
        legend="no fix",
    )
    d.stat(
        "API 5xx ratio",
        'sum(rate(api_requests_total{status=~"5.."}[1m])) / '
        "clamp_min(sum(rate(api_requests_total[1m])), 0.001)",
        (18, 0, 6, 4),
        unit="percentunit",
        steps=OK_WARN_BAD(0.01, 0.05),
        legend="api",
    )
    d.series(
        "Investigations by final status",
        [("sum by (status) (increase(autosre_incidents_total[15m]))", "{{status}}")],
        (0, 4, 12, 8),
        stack=True,
    )
    d.series(
        "Human decisions (approve / reject)",
        [
            (
                "sum by (decision, action) (increase(autosre_approvals_total[15m]))",
                "{{decision}} {{action}}",
            )
        ],
        (12, 4, 12, 8),
        stack=True,
    )
    d.series(
        "API request rate",
        [("sum by (route) (rate(api_requests_total[1m]))", "{{route}}")],
        (0, 12, 12, 8),
        "reqps",
    )
    d.series(
        "API p95 latency",
        [
            (
                "histogram_quantile(0.95, sum by (le, route) "
                "(rate(api_request_duration_seconds_bucket[1m])))",
                "{{route}}",
            )
        ],
        (12, 12, 12, 8),
        "s",
        OK_WARN_BAD(0.5, 1),
    )
    d.write()


if __name__ == "__main__":
    golden_signals()
    service_detail()
    database()
    autosre()
    print("wrote", sorted(p.name for p in OUT.glob("*.json")))
