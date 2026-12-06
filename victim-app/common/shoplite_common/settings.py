"""Environment-driven settings. Every knob a chaos injector may turn lives here."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _env(name: str, default: str) -> str:
    """An empty value counts as unset, so Compose can pass `VAR: ${VAR:-}` through."""
    return os.environ.get(name) or default


def _int(name: str, default: int) -> int:
    return int(_env(name, str(default)))


def _float(name: str, default: float) -> float:
    return float(_env(name, str(default)))


@dataclass(frozen=True)
class Settings:
    service_name: str
    database_url: str
    db_schema: str
    redis_url: str
    db_pool_size: int
    db_max_overflow: int
    db_pool_timeout_s: float
    inventory_url: str
    payments_url: str
    downstream_timeout_s: float
    simulated_work_ms: float
    otlp_endpoint: str
    log_level: str

    @classmethod
    def from_env(cls, service_name: str) -> Settings:
        return cls(
            service_name=service_name,
            database_url=os.environ.get(
                "DATABASE_URL", "postgresql+psycopg://autosre:autosre@localhost:5432/autosre"
            ),
            db_schema=os.environ.get("DB_SCHEMA", service_name),
            redis_url=os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
            db_pool_size=_int("DB_POOL_SIZE", 10),
            db_max_overflow=_int("DB_MAX_OVERFLOW", 5),
            db_pool_timeout_s=_float("DB_POOL_TIMEOUT_S", 5.0),
            inventory_url=os.environ.get("INVENTORY_URL", "http://localhost:8002"),
            payments_url=os.environ.get("PAYMENTS_URL", "http://localhost:8003"),
            downstream_timeout_s=_float("DOWNSTREAM_TIMEOUT_S", 2.0),
            simulated_work_ms=_float("SIMULATED_WORK_MS", 5.0),
            otlp_endpoint=os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", ""),
            log_level=os.environ.get("LOG_LEVEL", "INFO"),
        )
