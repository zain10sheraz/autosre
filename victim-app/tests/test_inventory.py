from __future__ import annotations

from collections.abc import Callable

import pytest
from conftest import load_service
from fastapi.testclient import TestClient
from shoplite_common.settings import Settings


@pytest.fixture
def client(make_settings: Callable[[str], Settings]) -> TestClient:
    return TestClient(load_service("inventory").create_app(make_settings("inventory")))


def stock(client: TestClient, sku: str) -> int:
    return int(client.get(f"/items/{sku}").json()["stock"])


def test_health_and_metrics(client: TestClient) -> None:
    assert client.get("/health").json()["status"] == "ok"
    client.get("/items")
    body = client.get("/metrics").text
    assert (
        'http_requests_total{method="GET",route="/items",service="inventory",status="200"} 1.0'
        in body
    )


def test_catalogue_is_seeded(client: TestClient) -> None:
    assert len(client.get("/items").json()) == 10


def test_reserve_decrements_stock_and_prices_lines(client: TestClient) -> None:
    before = stock(client, "SKU-1001")
    r = client.post(
        "/reserve",
        json={
            "order_id": "o1",
            "items": [{"sku": "SKU-1001", "qty": 2}, {"sku": "SKU-1003", "qty": 1}],
        },
    )
    assert r.status_code == 200
    assert r.json()["total_cents"] == 2 * 1899 + 899
    assert stock(client, "SKU-1001") == before - 2


def test_insufficient_stock_is_atomic(client: TestClient) -> None:
    inv = load_service("inventory")
    with client.app.state.runtime.sessions() as session:  # type: ignore[attr-defined]
        session.get(inv.Item, "SKU-1002").stock = 3
        session.commit()
    before = stock(client, "SKU-1001")
    r = client.post(
        "/reserve",
        json={
            "order_id": "o2",
            "items": [{"sku": "SKU-1001", "qty": 1}, {"sku": "SKU-1002", "qty": 4}],
        },
    )
    assert r.status_code == 409
    assert stock(client, "SKU-1001") == before  # first line rolled back with the second
    assert stock(client, "SKU-1002") == 3


def test_unknown_sku_404(client: TestClient) -> None:
    r = client.post("/reserve", json={"order_id": "o3", "items": [{"sku": "NOPE", "qty": 1}]})
    assert r.status_code == 404


def test_release_restores_stock_and_is_idempotent(client: TestClient) -> None:
    before = stock(client, "SKU-1004")
    client.post("/reserve", json={"order_id": "o4", "items": [{"sku": "SKU-1004", "qty": 5}]})
    assert client.post("/release", json={"order_id": "o4"}).json() == {"released_lines": 1}
    assert client.post("/release", json={"order_id": "o4"}).json() == {"released_lines": 0}
    assert stock(client, "SKU-1004") == before


def test_duplicate_reservation_rejected(client: TestClient) -> None:
    body = {"order_id": "o5", "items": [{"sku": "SKU-1005", "qty": 1}]}
    assert client.post("/reserve", json=body).status_code == 200
    assert client.post("/reserve", json=body).status_code == 409
