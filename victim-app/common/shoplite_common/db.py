"""SQLAlchemy engine factory. Postgres: one schema per service. SQLite: used in tests."""

from __future__ import annotations

from collections.abc import Callable, Iterator

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from .settings import Settings


class Base(DeclarativeBase):
    pass


def make_engine(settings: Settings) -> Engine:
    url = settings.database_url
    if url.startswith("sqlite"):
        return create_engine(
            url, connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
        )
    engine = create_engine(
        url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_s,
        pool_pre_ping=True,
    )
    schema = settings.db_schema

    @event.listens_for(engine, "connect")
    def _set_search_path(dbapi_conn, _record):  # type: ignore[no-untyped-def]
        with dbapi_conn.cursor() as cur:
            cur.execute(f'SET search_path TO "{schema}"')
        dbapi_conn.commit()

    return engine


def init_schema(engine: Engine, settings: Settings, base: type[DeclarativeBase]) -> None:
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            # Advisory lock: replicas/compose starting together must not race on DDL.
            conn.execute(text("SELECT pg_advisory_xact_lock(727001)"))
            conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{settings.db_schema}"'))
    # The search_path is set on connect, so create tables after the schema exists.
    engine.dispose()
    base.metadata.create_all(engine)


def session_dependency(factory: sessionmaker[Session]) -> Callable[[], Iterator[Session]]:
    def get_session() -> Iterator[Session]:
        with factory() as session:
            yield session

    return get_session
