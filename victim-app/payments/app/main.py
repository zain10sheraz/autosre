"""Payments: charges a card (simulated provider). Idempotent per order via Redis + unique key."""

from __future__ import annotations

import logging
import os
import time
import uuid

import redis
from fastapi import Depends, FastAPI, HTTPException
from shoplite_common.bootstrap import bootstrap
from shoplite_common.db import Base, session_dependency
from shoplite_common.settings import Settings
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import Payment
from .schemas import ChargeRequest, ChargeResponse

log = logging.getLogger("payments")
IDEM_TTL_S = 3600


def create_app(
    settings: Settings | None = None, redis_client: redis.Redis | None = None
) -> FastAPI:
    settings = settings or Settings.from_env("payments")
    # Deploy-time config: the "bad config deploy" incident changes these values.
    max_charge_cents = int(os.environ.get("PAYMENT_MAX_CHARGE_CENTS") or "1000000")
    provider_latency_ms = float(os.environ.get("PAYMENT_PROVIDER_LATENCY_MS") or "20")

    rt = bootstrap(settings, Base)
    app = rt.app
    get_session = session_dependency(rt.sessions)
    cache = redis_client or redis.Redis.from_url(
        settings.redis_url, socket_timeout=0.5, decode_responses=True
    )

    app.state.cache = cache

    def cached(order_id: str) -> ChargeResponse | None:
        try:
            raw = cache.get(f"payment:{order_id}")
        except redis.RedisError:
            log.warning("redis unavailable, falling back to DB idempotency")
            return None
        return ChargeResponse.model_validate_json(str(raw)) if raw else None

    def remember(result: ChargeResponse) -> None:
        try:
            cache.set(f"payment:{result.order_id}", result.model_dump_json(), ex=IDEM_TTL_S)
        except redis.RedisError:
            log.warning("redis unavailable, result not cached")

    @app.post("/charge", response_model=ChargeResponse)
    def charge(body: ChargeRequest, session: Session = Depends(get_session)) -> ChargeResponse:
        if hit := cached(body.order_id):
            return hit
        existing = session.scalar(select(Payment).where(Payment.order_id == body.order_id))
        if existing is None:
            time.sleep(provider_latency_ms / 1000)  # the external provider call
            reason: str | None = None
            if body.card_token == "tok_declined":
                reason = "card_declined"
            elif body.amount_cents > max_charge_cents:
                reason = "limit_exceeded"
            existing = Payment(
                id=str(uuid.uuid4()),
                order_id=body.order_id,
                amount_cents=body.amount_cents,
                status="declined" if reason else "approved",
                reason=reason,
            )
            session.add(existing)
            try:
                session.commit()
            except IntegrityError:  # concurrent duplicate request: return the winner
                session.rollback()
                existing = session.scalar(select(Payment).where(Payment.order_id == body.order_id))
                assert existing is not None
        result = ChargeResponse(
            payment_id=existing.id,
            order_id=existing.order_id,
            status=existing.status,
            amount_cents=existing.amount_cents,
            reason=existing.reason,
        )
        remember(result)
        if result.status == "declined":
            log.warning(
                "payment declined", extra={"order_id": body.order_id, "reason": result.reason}
            )
            raise HTTPException(402, detail=result.model_dump())
        log.info("payment approved", extra={"order_id": body.order_id, "amount": body.amount_cents})
        return result

    @app.get("/payments/{order_id}", response_model=ChargeResponse)
    def get_payment(order_id: str, session: Session = Depends(get_session)) -> ChargeResponse:
        row = session.scalar(select(Payment).where(Payment.order_id == order_id))
        if row is None:
            raise HTTPException(404, "no payment for order")
        return ChargeResponse(
            payment_id=row.id,
            order_id=row.order_id,
            status=row.status,
            amount_cents=row.amount_cents,
            reason=row.reason,
        )

    return app
