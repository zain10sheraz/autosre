"""Incident store: Postgres (jsonb) in the stack, an in-process dict for tests and offline use."""

from __future__ import annotations

import logging
import threading
from typing import Protocol

from api.models import IncidentRow

log = logging.getLogger("autosre.api")


class IncidentStore(Protocol):
    def save(self, row: IncidentRow) -> None: ...
    def get(self, incident_id: str) -> IncidentRow | None: ...
    def list(self, limit: int = 100) -> list[IncidentRow]: ...


class InMemoryIncidentStore:
    def __init__(self) -> None:
        self._rows: dict[str, str] = {}
        self._lock = threading.Lock()

    def save(self, row: IncidentRow) -> None:
        with self._lock:
            self._rows[row.id] = row.model_dump_json()

    def get(self, incident_id: str) -> IncidentRow | None:
        with self._lock:
            raw = self._rows.get(incident_id)
        return IncidentRow.model_validate_json(raw) if raw else None

    def list(self, limit: int = 100) -> list[IncidentRow]:
        with self._lock:
            rows = [IncidentRow.model_validate_json(r) for r in self._rows.values()]
        return sorted(rows, key=lambda r: -r.created_at)[:limit]


class PgIncidentStore:
    """One row per incident; the whole record is a jsonb document (it is read and written whole)."""

    def __init__(self, dsn: str, table: str = "incidents", *, pool_size: int = 10) -> None:
        import re

        from psycopg_pool import ConnectionPool

        if not re.match(r"^[a-z_][a-z0-9_]*$", table):
            raise ValueError(f"bad table name {table!r}")
        self.dsn, self.table = dsn, table
        # A pool, not a connection per call: many users share a few database connections, and
        # a burst waits (up to 10 s) for a free one instead of opening hundreds.
        self._pool = ConnectionPool(
            dsn,
            min_size=1,
            max_size=pool_size,
            kwargs={"autocommit": True, "connect_timeout": 5},
            timeout=10,
            open=False,
        )
        self._pool.open(wait=True, timeout=5)
        with self._pool.connection() as conn:
            conn.execute(
                f"""CREATE TABLE IF NOT EXISTS {table} (
                    id text PRIMARY KEY, created_at double precision NOT NULL,
                    updated_at double precision NOT NULL, doc jsonb NOT NULL)"""
            )

    def save(self, row: IncidentRow) -> None:
        from psycopg.types.json import Jsonb

        doc = Jsonb(row.model_dump(mode="json"))
        with self._pool.connection() as conn:
            conn.execute(
                f"""INSERT INTO {self.table} (id, created_at, updated_at, doc)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (id) DO UPDATE SET updated_at = EXCLUDED.updated_at,
                                                   doc = EXCLUDED.doc""",
                (row.id, row.created_at, row.updated_at, doc),
            )

    def get(self, incident_id: str) -> IncidentRow | None:
        with self._pool.connection() as conn:
            r = conn.execute(
                f"SELECT doc FROM {self.table} WHERE id = %s", (incident_id,)
            ).fetchone()
        return IncidentRow.model_validate(r[0]) if r else None

    def list(self, limit: int = 100) -> list[IncidentRow]:
        with self._pool.connection() as conn:
            rows = conn.execute(
                f"SELECT doc FROM {self.table} ORDER BY created_at DESC LIMIT %s", (limit,)
            ).fetchall()
        return [IncidentRow.model_validate(r[0]) for r in rows]


def build_store(dsn: str) -> IncidentStore:
    try:
        return PgIncidentStore(dsn)
    except Exception as exc:
        log.warning(
            "postgres unavailable (%s); incidents are kept in memory only", type(exc).__name__
        )
        return InMemoryIncidentStore()
