"""Wire the shared pieces (logging, metrics, tracing, DB, /health) into a FastAPI app."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import FastAPI
from sqlalchemy import Engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from . import metrics as metrics_mod
from .db import init_schema, make_engine
from .logging import setup_logging
from .metrics import Metrics
from .settings import Settings
from .tracing import instrument_app, setup_tracing


@dataclass
class Runtime:
    app: FastAPI
    settings: Settings
    metrics: Metrics
    engine: Engine
    sessions: sessionmaker[Session]


def bootstrap(settings: Settings, base: type[DeclarativeBase], version: str = "1.0.0") -> Runtime:
    setup_logging(settings.service_name, settings.log_level)
    setup_tracing(settings.service_name, settings.otlp_endpoint)
    engine = make_engine(settings)
    init_schema(engine, settings, base)
    sessions = sessionmaker(engine, expire_on_commit=False)
    metrics = Metrics(settings.service_name)
    metrics.watch_pool(engine)

    app = FastAPI(title=f"ShopLite {settings.service_name}", version=version)
    metrics_mod.install(app, metrics)

    @app.get("/health")
    def health() -> dict[str, str]:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok", "service": settings.service_name, "version": version}

    instrument_app(app, engine)
    rt = Runtime(app, settings, metrics, engine, sessions)
    app.state.runtime = rt
    return rt
