from __future__ import annotations

import math

import httpx
import pytest

from chaos.config import load_config as load_chaos
from ml.dataset.config import load_config
from ml.dataset.episodes import plan_episodes
from ml.dataset.sources import LokiClient, PromClient


def prom(handler: httpx.MockTransport) -> PromClient:
    return PromClient("http://prom", httpx.Client(transport=handler))


def test_query_range_parses_series_and_nan() -> None:
    body = {
        "status": "success",
        "data": {
            "result": [
                {"metric": {"service": "orders"}, "values": [[100, "1.5"], [105, "NaN"]]},
            ]
        },
    }
    client = prom(httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    (series,) = client.query_range("x", 100, 105, 5)
    assert series.labels == {"service": "orders"}
    assert series.points[0] == (100.0, 1.5)
    assert math.isnan(series.points[1][1])


def test_prometheus_error_status_raises() -> None:
    client = prom(httpx.MockTransport(lambda r: httpx.Response(200, json={"status": "error"})))
    with pytest.raises(RuntimeError, match="prometheus error"):
        client.query_range("x", 0, 10, 5)


def test_instant_returns_none_when_empty_or_nan() -> None:
    empty = {"status": "success", "data": {"result": []}}
    nan = {"status": "success", "data": {"result": [{"metric": {}, "value": [1, "NaN"]}]}}
    assert prom(httpx.MockTransport(lambda r: httpx.Response(200, json=empty))).instant("x") is None
    assert prom(httpx.MockTransport(lambda r: httpx.Response(200, json=nan))).instant("x") is None


def test_loki_pages_and_sorts_lines() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        start = int(request.url.params["start"])
        values = [[str(start + 2), "b"], [str(start + 1), "a"]]
        stream = {"stream": {"service": "orders", "level": "INFO"}, "values": values}
        return httpx.Response(200, json={"data": {"result": [stream]}})

    client = LokiClient("http://loki", httpx.Client(transport=httpx.MockTransport(handler)))
    lines = client.paged('{service="orders"}', 0, 90, page_s=30, limit=5000)
    assert len(lines) == 6  # three 30 s pages
    assert [x.ts_ns for x in lines] == sorted(x.ts_ns for x in lines)
    assert lines[0].service == "orders" and lines[0].level == "INFO"


def test_loki_page_hitting_the_limit_is_split_not_dropped() -> None:
    """A burst of traceback lines fills a page: the pager must halve the range, losing nothing."""

    def handler(request: httpx.Request) -> httpx.Response:
        start, end = int(request.url.params["start"]), int(request.url.params["end"])
        limit = int(request.url.params["limit"])
        span_s = (end - start) / 1e9
        n = min(limit, int(span_s * 10))  # 10 lines/s, but never more than `limit`
        values = [[str(start + i), "x"] for i in range(n)]
        return httpx.Response(200, json={"data": {"result": [{"stream": {}, "values": values}]}})

    client = LokiClient("http://loki", httpx.Client(transport=httpx.MockTransport(handler)))
    lines = client.paged("{}", 0, 30, page_s=30, limit=100)  # 300 lines needed, 100 per query
    assert len(lines) == 300


def test_loki_unsplittable_burst_is_an_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        values = [[str(i), "x"] for i in range(3)]
        return httpx.Response(200, json={"data": {"result": [{"stream": {}, "values": values}]}})

    client = LokiClient("http://loki", httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(RuntimeError, match="log lines"):
        client.paged("{}", 0, 30, page_s=30, limit=3)


def test_plan_is_round_robin_covers_every_type_and_assigns_splits() -> None:
    cfg, chaos = load_config(), load_chaos()
    plan = plan_episodes(cfg, chaos)
    n_types = len(chaos.failures)
    assert len(plan) == n_types * cfg.collect.chaos_episodes_per_type + cfg.collect.normal_episodes
    first_round = [e.failure_type for e in plan[:n_types]]
    assert set(first_round) == set(chaos.failures)  # stopping early still covers all types
    assert plan[n_types].kind == "normal"
    assert len({e.id for e in plan}) == len(plan)
    assert {e.split for e in plan} == {"train", "test"}
    normal_users = [e.users for e in plan if e.kind == "normal"]
    assert normal_users == cfg.collect.normal_users[: cfg.collect.normal_episodes]
