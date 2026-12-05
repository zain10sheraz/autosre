"""Orders against mocked downstreams, plus a full orders -> inventory -> payments flow."""

from __future__ import annotations

from collections.abc import Callable

import fakeredis
import httpx
import pytest
from conftest import ClientTransport, load_service
from fastapi.testclient import TestClient
from shoplite_common.settings import Settings

ORDER = {"customer_id": "c1", "items": [{"sku": "SKU-1001", "qty": 2}]}
RESERVED = {
    "order_id": "x",
    "lines": [{"sku": "SKU-1001", "qty": 2, "unit_price_cents": 1899}],
    "total_cents": 3798,
}


def orders_client(
    make_settings: Callable[[str], Settings],
    inventory: httpx.BaseTransport,
    payments: httpx.BaseTransport,
) -> TestClient:
    app = load_service("orders").create_app(make_settings("orders"), inventory, payments)
    return TestClient(app)


def handler(status: int, body: dict | None = None, calls: list[str] | None = None):  # type: ignore[no-untyped-def]
    def _handle(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(request.url.path)
        return httpx.Response(status, json=body or {})

    return httpx.MockTransport(_handle)


def test_confirmed_order(make_settings: Callable[[str], Settings]) -> None:
    client = orders_client(
        make_settings, handler(200, RESERVED), handler(200, {"status": "approved"})
    )
    r = client.post("/orders", json=ORDER)
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "confirmed"
    assert body["total_cents"] == 3798
    assert client.get(f"/orders/{body['id']}").json()["items"][0]["sku"] == "SKU-1001"


def test_out_of_stock_is_rejected(make_settings: Callable[[str], Settings]) -> None:
    client = orders_client(make_settings, handler(409), handler(200))
    r = client.post("/orders", json=ORDER)
    assert r.status_code == 409
    assert r.json()["status"] == "rejected"


def test_declined_payment_releases_stock(make_settings: Callable[[str], Settings]) -> None:
    calls: list[str] = []
    client = orders_client(
        make_settings, handler(200, RESERVED, calls), handler(402, {"detail": "declined"})
    )
    r = client.post("/orders", json=ORDER)
    assert r.status_code == 402
    assert r.json()["status"] == "payment_declined"
    assert calls == ["/reserve", "/release"]


def test_payment_timeout_returns_504_and_releases(make_settings: Callable[[str], Settings]) -> None:
    calls: list[str] = []

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    client = orders_client(make_settings, handler(200, RESERVED, calls), httpx.MockTransport(boom))
    r = client.post("/orders", json=ORDER)
    assert r.status_code == 504
    assert r.json()["reason"] == "payment_timeout"
    assert calls == ["/reserve", "/release"]


def test_inventory_down_returns_502(make_settings: Callable[[str], Settings]) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    client = orders_client(make_settings, httpx.MockTransport(down), handler(200))
    assert client.post("/orders", json=ORDER).status_code == 502


def test_validation_rejects_empty_cart(make_settings: Callable[[str], Settings]) -> None:
    client = orders_client(make_settings, handler(200), handler(200))
    assert client.post("/orders", json={"customer_id": "c", "items": []}).status_code == 422


def test_list_orders_by_customer(make_settings: Callable[[str], Settings]) -> None:
    client = orders_client(make_settings, handler(200, RESERVED), handler(200))
    client.post("/orders", json=ORDER)
    client.post("/orders", json={**ORDER, "customer_id": "other"})
    assert len(client.get("/orders", params={"customer_id": "c1"}).json()) == 1


def test_full_flow_across_all_three_services(make_settings: Callable[[str], Settings]) -> None:
    redis_client = fakeredis.FakeRedis(decode_responses=True)
    inv = TestClient(load_service("inventory").create_app(make_settings("inventory")))
    pay = TestClient(load_service("payments").create_app(make_settings("payments"), redis_client))
    before = inv.get("/items/SKU-1001").json()["stock"]
    orders = orders_client(make_settings, ClientTransport(inv), ClientTransport(pay))
    r = orders.post("/orders", json=ORDER)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "confirmed"
    assert inv.get("/items/SKU-1001").json()["stock"] == before - 2
    assert pay.get(f"/payments/{r.json()['id']}").json()["amount_cents"] == 3798

    declined = orders.post("/orders", json={**ORDER, "card_token": "tok_declined"})
    assert declined.status_code == 402
    assert inv.get("/items/SKU-1001").json()["stock"] == before - 2  # stock returned


@pytest.mark.parametrize("path", ["/health", "/metrics"])
def test_ops_endpoints(make_settings: Callable[[str], Settings], path: str) -> None:
    client = orders_client(make_settings, handler(200), handler(200))
    assert client.get(path).status_code == 200
