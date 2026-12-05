from __future__ import annotations

from collections.abc import Callable

import fakeredis
import httpx
import pytest
from conftest import load_service
from fastapi.testclient import TestClient
from shoplite_common.settings import Settings


@pytest.fixture
def client(make_settings: Callable[[str], Settings]) -> TestClient:
    redis_client = fakeredis.FakeRedis(decode_responses=True)
    app = load_service("payments").create_app(make_settings("payments"), redis_client)
    return TestClient(app)


def charge(client: TestClient, order_id: str, **overrides: object) -> httpx.Response:
    body = {"order_id": order_id, "amount_cents": 2500, **overrides}
    return client.post("/charge", json=body)


def test_approves_a_charge(client: TestClient) -> None:
    r = charge(client, "o1")
    assert r.status_code == 200
    assert r.json()["status"] == "approved"


def test_charge_is_idempotent_per_order(client: TestClient) -> None:
    first = charge(client, "o2").json()
    second = charge(client, "o2").json()
    assert first["payment_id"] == second["payment_id"]


def test_declined_card_returns_402(client: TestClient) -> None:
    r = charge(client, "o3", card_token="tok_declined")
    assert r.status_code == 402
    assert r.json()["detail"]["reason"] == "card_declined"


def test_declined_charge_is_remembered(client: TestClient) -> None:
    charge(client, "o4", card_token="tok_declined")
    assert client.get("/payments/o4").json()["status"] == "declined"


def test_rejects_non_positive_amount(client: TestClient) -> None:
    assert charge(client, "o5", amount_cents=0).status_code == 422


def test_idempotency_survives_redis_loss(client: TestClient) -> None:
    first = charge(client, "o6").json()
    client.app.state.cache.flushall()  # type: ignore[attr-defined]
    again = charge(client, "o6").json()
    assert again["payment_id"] == first["payment_id"]  # served from the DB unique key
