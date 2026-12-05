from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class LineItemIn(BaseModel):
    sku: str
    qty: int = Field(gt=0, le=100)


class OrderIn(BaseModel):
    customer_id: str = Field(min_length=1, max_length=64)
    items: list[LineItemIn] = Field(min_length=1, max_length=20)
    card_token: str = "tok_visa"


class LineItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    sku: str
    qty: int
    unit_price_cents: int


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    customer_id: str
    status: str
    reason: str | None = None
    total_cents: int
    items: list[LineItemOut]
