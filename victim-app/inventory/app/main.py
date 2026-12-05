"""Inventory: catalogue, stock levels, and all-or-nothing reservations."""

from __future__ import annotations

import logging
import time

from fastapi import Depends, FastAPI, HTTPException
from shoplite_common.bootstrap import bootstrap
from shoplite_common.db import Base, session_dependency
from shoplite_common.settings import Settings
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .models import Item, Reservation
from .schemas import (
    ItemOut,
    ReleaseRequest,
    ReservedLine,
    ReserveRequest,
    ReserveResponse,
    RestockRequest,
)
from .seed import seed

log = logging.getLogger("inventory")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env("inventory")
    rt = bootstrap(settings, Base)
    seed(rt.sessions)
    app = rt.app
    get_session = session_dependency(rt.sessions)

    @app.get("/items", response_model=list[ItemOut])
    def list_items(session: Session = Depends(get_session)) -> list[Item]:
        return list(session.scalars(select(Item).order_by(Item.sku)))

    @app.get("/items/{sku}", response_model=ItemOut)
    def get_item(sku: str, session: Session = Depends(get_session)) -> Item:
        item = session.get(Item, sku)
        if item is None:
            raise HTTPException(404, f"unknown sku {sku}")
        return item

    @app.post("/items/{sku}/restock", response_model=ItemOut)
    def restock(sku: str, body: RestockRequest, session: Session = Depends(get_session)) -> Item:
        item = session.get(Item, sku)
        if item is None:
            raise HTTPException(404, f"unknown sku {sku}")
        item.stock += body.qty
        session.commit()
        return item

    @app.post("/reserve", response_model=ReserveResponse)
    def reserve(body: ReserveRequest, session: Session = Depends(get_session)) -> ReserveResponse:
        if settings.simulated_work_ms:
            time.sleep(settings.simulated_work_ms / 1000)
        if session.scalar(
            select(Reservation).where(Reservation.order_id == body.order_id).limit(1)
        ):
            raise HTTPException(409, f"order {body.order_id} already reserved")
        wanted: dict[str, int] = {}
        for line in body.items:
            wanted[line.sku] = wanted.get(line.sku, 0) + line.qty
        lines: list[ReservedLine] = []
        # Sorted SKUs keep lock order identical across requests, so no deadlocks.
        for sku in sorted(wanted):
            qty = wanted[sku]
            item = session.get(Item, sku)
            if item is None:
                session.rollback()
                raise HTTPException(404, f"unknown sku {sku}")
            # Conditional UPDATE: the stock check and decrement are one atomic statement.
            result = session.execute(
                update(Item)
                .where(Item.sku == sku, Item.stock >= qty)
                .values(stock=Item.stock - qty)
            )
            if result.rowcount != 1:  # type: ignore[attr-defined]
                session.rollback()
                log.warning("insufficient stock", extra={"sku": sku, "wanted": qty})
                raise HTTPException(409, f"insufficient stock for {sku}")
            session.add(Reservation(order_id=body.order_id, sku=sku, qty=qty))
            lines.append(ReservedLine(sku=sku, qty=qty, unit_price_cents=item.price_cents))
        session.commit()
        total = sum(line.qty * line.unit_price_cents for line in lines)
        return ReserveResponse(order_id=body.order_id, lines=lines, total_cents=total)

    @app.post("/release")
    def release(body: ReleaseRequest, session: Session = Depends(get_session)) -> dict[str, int]:
        held = session.scalars(
            select(Reservation).where(
                Reservation.order_id == body.order_id, Reservation.status == "held"
            )
        ).all()
        for r in held:
            session.execute(update(Item).where(Item.sku == r.sku).values(stock=Item.stock + r.qty))
            r.status = "released"
        session.commit()
        return {"released_lines": len(held)}

    return app
