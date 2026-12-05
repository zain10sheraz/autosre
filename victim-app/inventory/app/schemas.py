from __future__ import annotations

from pydantic import BaseModel, Field


class ItemOut(BaseModel):
    sku: str
    name: str
    price_cents: int
    stock: int


class LineItem(BaseModel):
    sku: str
    qty: int = Field(gt=0, le=100)


class ReserveRequest(BaseModel):
    order_id: str
    items: list[LineItem] = Field(min_length=1)


class ReservedLine(BaseModel):
    sku: str
    qty: int
    unit_price_cents: int


class ReserveResponse(BaseModel):
    order_id: str
    lines: list[ReservedLine]
    total_cents: int


class ReleaseRequest(BaseModel):
    order_id: str


class RestockRequest(BaseModel):
    qty: int = Field(gt=0)
