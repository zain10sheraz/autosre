from __future__ import annotations

from pydantic import BaseModel, Field


class ChargeRequest(BaseModel):
    order_id: str
    amount_cents: int = Field(gt=0)
    card_token: str = "tok_visa"


class ChargeResponse(BaseModel):
    payment_id: str
    order_id: str
    status: str
    amount_cents: int
    reason: str | None = None
