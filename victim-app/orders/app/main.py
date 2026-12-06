"""Orders: orchestrates inventory reservation then payment, compensating on failure."""

from __future__ import annotations

import logging
import uuid

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from shoplite_common.bootstrap import bootstrap
from shoplite_common.client import DownstreamClient
from shoplite_common.db import Base, session_dependency
from shoplite_common.settings import Settings
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Order, OrderItem
from .schemas import OrderIn, OrderOut

log = logging.getLogger("orders")


def create_app(
    settings: Settings | None = None,
    inventory_transport: httpx.BaseTransport | None = None,
    payments_transport: httpx.BaseTransport | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env("orders")
    rt = bootstrap(settings, Base)
    app = rt.app
    get_session = session_dependency(rt.sessions)
    inventory = DownstreamClient(
        rt.metrics,
        "inventory",
        settings.inventory_url,
        settings.downstream_timeout_s,
        inventory_transport,
    )
    payments = DownstreamClient(
        rt.metrics,
        "payments",
        settings.payments_url,
        settings.downstream_timeout_s,
        payments_transport,
    )
    rt.closers += [inventory.close, payments.close]

    def finish(session: Session, order: Order, status: str, reason: str | None = None) -> Order:
        order.status = status
        order.reason = reason
        session.commit()
        rt.metrics.orders.labels(status).inc()
        log.info(
            "order finished",
            extra={
                "order_id": order.id,
                "status": status,
                "reason": reason,
                "total": order.total_cents,
            },
        )
        return order

    def fail(order: Order, code: int, session: Session, status: str, reason: str) -> JSONResponse:
        finish(session, order, status, reason)
        return JSONResponse(OrderOut.model_validate(order).model_dump(), status_code=code)

    def release_stock(order_id: str) -> None:
        try:
            inventory.post("/release", {"order_id": order_id})
        except httpx.HTTPError:
            log.error("stock release failed, needs reconciliation", extra={"order_id": order_id})

    @app.post("/orders", response_model=OrderOut, status_code=201)
    def create_order(
        body: OrderIn, session: Session = Depends(get_session)
    ) -> OrderOut | JSONResponse:
        order = Order(id=str(uuid.uuid4()), customer_id=body.customer_id, status="pending")
        session.add(order)
        # The order row lives in this request's transaction until the saga finishes, so the
        # request holds one DB connection while it waits on inventory and payments.
        session.flush()

        try:
            reserved = inventory.post(
                "/reserve",
                {"order_id": order.id, "items": [i.model_dump() for i in body.items]},
            )
        except httpx.TimeoutException:
            return fail(order, 504, session, "failed", "inventory_timeout")
        except httpx.HTTPError:
            return fail(order, 502, session, "failed", "inventory_unreachable")
        if reserved.status_code == 409:
            return fail(order, 409, session, "rejected", "out_of_stock")
        if reserved.status_code == 404:
            return fail(order, 422, session, "rejected", "unknown_sku")
        if reserved.status_code != 200:
            return fail(order, 502, session, "failed", f"inventory_{reserved.status_code}")

        data = reserved.json()
        order.total_cents = data["total_cents"]
        order.items = [
            OrderItem(sku=ln["sku"], qty=ln["qty"], unit_price_cents=ln["unit_price_cents"])
            for ln in data["lines"]
        ]

        try:
            paid = payments.post(
                "/charge",
                {
                    "order_id": order.id,
                    "amount_cents": order.total_cents,
                    "card_token": body.card_token,
                },
            )
        except httpx.TimeoutException:
            release_stock(order.id)
            return fail(order, 504, session, "failed", "payment_timeout")
        except httpx.HTTPError:
            release_stock(order.id)
            return fail(order, 502, session, "failed", "payment_unreachable")
        if paid.status_code == 402:
            release_stock(order.id)
            return fail(order, 402, session, "payment_declined", "payment_declined")
        if paid.status_code != 200:
            release_stock(order.id)
            return fail(order, 502, session, "failed", f"payment_{paid.status_code}")

        finish(session, order, "confirmed")
        return OrderOut.model_validate(order)

    @app.get("/orders/{order_id}", response_model=OrderOut)
    def get_order(order_id: str, session: Session = Depends(get_session)) -> Order:
        order = session.get(Order, order_id)
        if order is None:
            raise HTTPException(404, "order not found")
        return order

    @app.get("/orders", response_model=list[OrderOut])
    def list_orders(
        customer_id: str,
        limit: int = Query(20, ge=1, le=100),
        session: Session = Depends(get_session),
    ) -> list[Order]:
        stmt = (
            select(Order)
            .where(Order.customer_id == customer_id)
            .order_by(Order.created_at.desc())
            .limit(limit)
        )
        return list(session.scalars(stmt))

    return app
