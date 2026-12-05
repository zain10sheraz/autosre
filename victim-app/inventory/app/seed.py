from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from .models import Item

CATALOG = [
    ("SKU-1001", "Espresso beans 1kg", 1899),
    ("SKU-1002", "Pour-over kettle", 4999),
    ("SKU-1003", "Ceramic mug", 899),
    ("SKU-1004", "Paper filters x100", 499),
    ("SKU-1005", "Hand grinder", 5999),
    ("SKU-1006", "Milk frother", 1999),
    ("SKU-1007", "Digital scale", 2499),
    ("SKU-1008", "Travel tumbler", 2199),
    ("SKU-1009", "Matcha tin", 2899),
    ("SKU-1010", "Tea infuser", 799),
]


def seed(sessions: sessionmaker[Session], stock: int = 100_000) -> None:
    with sessions() as session:
        if session.scalar(select(func.count()).select_from(Item)):
            return
        session.add_all(Item(sku=s, name=n, price_cents=p, stock=stock) for s, n, p in CATALOG)
        session.commit()
