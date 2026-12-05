"""Steady, realistic shopper traffic against the orders service."""

from __future__ import annotations

import random

from locust import HttpUser, between, task

SKUS = [f"SKU-{n}" for n in range(1001, 1011)]


class Shopper(HttpUser):
    wait_time = between(0.5, 2.0)

    def on_start(self) -> None:
        self.customer = f"cust-{random.randint(1, 200)}"
        self.recent: list[str] = []

    @task(6)
    def place_order(self) -> None:
        items = [
            {"sku": random.choice(SKUS), "qty": random.randint(1, 3)}
            for _ in range(random.randint(1, 3))
        ]
        # ~3% of shoppers use a card that gets declined: a realistic baseline error rate.
        token = "tok_declined" if random.random() < 0.03 else "tok_visa"
        body = {"customer_id": self.customer, "items": items, "card_token": token}
        with self.client.post("/orders", json=body, name="POST /orders", catch_response=True) as r:
            if r.status_code == 201:
                self.recent.append(r.json()["id"])
                self.recent = self.recent[-10:]
            elif r.status_code == 402:
                r.success()  # an expected business outcome, not a failure
            else:
                r.failure(f"HTTP {r.status_code}")

    @task(3)
    def view_order(self) -> None:
        if self.recent:
            self.client.get(f"/orders/{random.choice(self.recent)}", name="GET /orders/{id}")

    @task(2)
    def order_history(self) -> None:
        self.client.get(
            "/orders", params={"customer_id": self.customer}, name="GET /orders?customer_id"
        )
