"""Wire the shared pieces (logging, metrics, tracing, DB, /health) into a FastAPI app."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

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
    closers: list[Callable[[], None]] = field(default_factory=list)


def bootstrap(settings: Settings, base: type[DeclarativeBase], version: str = "1.0.0") -> Runtime:
    setup_logging(settings.service_name, settings.log_level)
    setup_tracing(settings.service_name, settings.otlp_endpoint)
    engine = make_engine(settings)
    init_schema(engine, settings, base)
    sessions = sessionmaker(engine, expire_on_commit=False)
    metrics = Metrics(settings.service_name)
    metrics.watch_pool(engine)

    closers: list[Callable[[], None]] = []

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        for close in closers:
            close()
        engine.dispose()

    app = FastAPI(title=f"ShopLite {settings.service_name}", version=version, lifespan=lifespan)
    metrics_mod.install(app, metrics)

    @app.get("/health")
    def health() -> dict[str, str]:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok", "service": settings.service_name, "version": version}

    instrument_app(app, engine)
    rt = Runtime(app, settings, metrics, engine, sessions, closers)
    app.state.runtime = rt
    return rt
