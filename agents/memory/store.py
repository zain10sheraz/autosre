"""Incident memory: what past incidents looked like and how they were fixed.

Only incidents whose fix was tested and approved by the Reviewer are stored (`fix_verified`), so
memory holds resolutions that worked, not guesses. Entries come from the agent's own earlier
runs, never from benchmark ground truth.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Literal, Protocol

from pydantic import BaseModel

from agents.memory.embed import Embedder, cosine

log = logging.getLogger("autosre.memory")
IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")


class IncidentRecord(BaseModel):
    incident_id: str
    service: str
    fix_class: str
    symptoms: str  # the alert as it first looked
    root_cause: str  # diagnosis summary
    mechanism: str
    resolution: str  # what the verified fix did
    outcome: Literal["fix_verified"] = "fix_verified"
    source: str = "agent"

    def text(self) -> str:
        """What gets embedded: symptoms plus what was found and done."""
        return "\n".join([self.symptoms, self.root_cause, self.mechanism, self.resolution])


class Hit(BaseModel):
    similarity: float
    record: IncidentRecord


class MemoryStore(Protocol):
    def add(self, record: IncidentRecord) -> None: ...
    def search(self, query: str, top_k: int, min_similarity: float) -> list[Hit]: ...
    def count(self) -> int: ...
    def clear(self) -> None: ...


class InMemoryStore:
    """For tests and for runs without a database."""

    def __init__(self, embedder: Embedder) -> None:
        self.embedder = embedder
        self._rows: dict[str, tuple[IncidentRecord, list[float]]] = {}

    def add(self, record: IncidentRecord) -> None:
        self._rows[record.incident_id] = (record, self.embedder.embed(record.text()))

    def search(self, query: str, top_k: int, min_similarity: float) -> list[Hit]:
        q = self.embedder.embed(query)
        scored = [Hit(similarity=cosine(q, vec), record=rec) for rec, vec in self._rows.values()]
        scored = [h for h in scored if h.similarity >= min_similarity]
        return sorted(scored, key=lambda h: -h.similarity)[:top_k]

    def count(self) -> int:
        return len(self._rows)

    def clear(self) -> None:
        self._rows.clear()


def vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"


class PgVectorStore:
    """Postgres + pgvector (the `pgvector/pgvector` image in docker-compose). Cosine distance."""

    def __init__(self, dsn: str, embedder: Embedder, table: str = "incident_memory") -> None:
        if not IDENT.match(table):
            raise ValueError(f"bad table name {table!r}")
        self.dsn, self.embedder, self.table = dsn, embedder, table
        self._ensure_schema()

    def _connect(self) -> Any:
        import psycopg

        return psycopg.connect(self.dsn, connect_timeout=5, autocommit=True)

    def _ensure_schema(self) -> None:
        with self._connect() as conn:
            conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
            conn.execute(
                f"""CREATE TABLE IF NOT EXISTS {self.table} (
                    incident_id text PRIMARY KEY, service text NOT NULL, fix_class text NOT NULL,
                    symptoms text NOT NULL, root_cause text NOT NULL, mechanism text NOT NULL,
                    resolution text NOT NULL, outcome text NOT NULL, source text NOT NULL,
                    created_at timestamptz NOT NULL DEFAULT now(),
                    embedding vector({self.embedder.dim}) NOT NULL)"""
            )

    def add(self, record: IncidentRecord) -> None:
        vec = vector_literal(self.embedder.embed(record.text()))
        with self._connect() as conn:
            conn.execute(
                f"""INSERT INTO {self.table}
                    (incident_id, service, fix_class, symptoms, root_cause, mechanism, resolution,
                     outcome, source, embedding)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)
                    ON CONFLICT (incident_id) DO UPDATE SET
                      service = EXCLUDED.service, fix_class = EXCLUDED.fix_class,
                      symptoms = EXCLUDED.symptoms, root_cause = EXCLUDED.root_cause,
                      mechanism = EXCLUDED.mechanism, resolution = EXCLUDED.resolution,
                      outcome = EXCLUDED.outcome, source = EXCLUDED.source,
                      embedding = EXCLUDED.embedding""",
                (
                    record.incident_id,
                    record.service,
                    record.fix_class,
                    record.symptoms,
                    record.root_cause,
                    record.mechanism,
                    record.resolution,
                    record.outcome,
                    record.source,
                    vec,
                ),
            )

    def search(self, query: str, top_k: int, min_similarity: float) -> list[Hit]:
        vec = vector_literal(self.embedder.embed(query))
        with self._connect() as conn:
            rows = conn.execute(
                f"""SELECT incident_id, service, fix_class, symptoms, root_cause, mechanism,
                           resolution, outcome, source, 1 - (embedding <=> %s::vector) AS sim
                    FROM {self.table} ORDER BY embedding <=> %s::vector LIMIT %s""",
                (vec, vec, top_k),
            ).fetchall()
        keys = list(IncidentRecord.model_fields)[:9]
        hits = [
            Hit(
                similarity=float(r[9]), record=IncidentRecord(**dict(zip(keys, r[:9], strict=True)))
            )
            for r in rows
        ]
        return [h for h in hits if h.similarity >= min_similarity]

    def count(self) -> int:
        with self._connect() as conn:
            row = conn.execute(f"SELECT count(*) FROM {self.table}").fetchone()
        return int(row[0]) if row else 0

    def clear(self) -> None:
        with self._connect() as conn:
            conn.execute(f"TRUNCATE {self.table}")


class PastIncidents:
    """What the agents hold: search for the tool/prompt, remember at the end of a run."""

    def __init__(self, store: MemoryStore, min_similarity: float) -> None:
        self.store = store
        self.min_similarity = min_similarity

    def hits(self, query: str, top_k: int) -> list[Hit]:
        try:
            return self.store.search(query, top_k, self.min_similarity)
        except Exception as exc:  # a down database must not break an investigation
            log.warning("incident memory unavailable: %s", exc)
            return []

    def search(self, query: str, top_k: int) -> list[dict[str, Any]]:
        """The shape `search_past_incidents` prints."""
        return [
            {
                "similarity": round(h.similarity, 2),
                "service": h.record.service,
                "root_cause": h.record.root_cause,
                "mechanism": h.record.mechanism,
                "fix_class": h.record.fix_class,
                "resolution": h.record.resolution,
            }
            for h in self.hits(query, top_k)
        ]

    def remember(self, record: IncidentRecord) -> bool:
        try:
            self.store.add(record)
            return True
        except Exception as exc:
            log.warning("could not store incident in memory: %s", exc)
            return False
