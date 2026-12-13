"""Production wiring: `uvicorn api.main:make_app --factory` (or `make api`).

Heavy parts (ranker, Prometheus/Loki clients, the Fixer's sandbox) are built on the first
investigation, not at import time, so `/health` and the read endpoints come up instantly.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI

from agents.config import load_config
from agents.pg import postgres_dsn
from agents.state import Alert, IncidentState
from agents.wiring import Runtime, build_fix_env, build_runtime
from api.actions import DockerExecutor
from api.app import create_app
from api.auth import LoginConfig
from api.store import build_store

ROOT = Path(__file__).resolve().parents[1]


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {"ts": round(record.created, 3), "level": record.levelname, "logger": record.name}
        out["msg"] = record.getMessage()
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)[-600:]
        return json.dumps(out)


# Where the console runs in development (npm run dev uses 3001, `next start` too).
DEFAULT_CORS = "http://localhost:3001,http://127.0.0.1:3001,http://localhost:3000"


def make_app() -> FastAPI:
    load_dotenv(ROOT / ".env")
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)

    cfg = load_config()
    holder: dict[str, Runtime] = {}
    lock = threading.Lock()

    def runtime() -> Runtime:
        with lock:
            if "rt" not in holder:
                holder["rt"] = build_runtime(cfg)
            return holder["rt"]

    def investigate(
        alert: Alert, on_state: Callable[[IncidentState], None] | None = None
    ) -> IncidentState:
        return runtime().investigate(alert, on_state)

    def default_alert() -> Alert:
        from agents.run import make_alert

        return make_alert(runtime().ctx.prom, time.time() - 5)

    demo = None
    if os.environ.get("AUTOSRE_DEMO") == "1":
        from api.demo import ChaosDemo
        from chaos.cli import build_engine

        demo = ChaosDemo(build_engine())

    executor = DockerExecutor(build_fix_env(cfg).publisher, ROOT, cfg.tools.services)
    email, password = (
        os.environ.get("AUTOSRE_ADMIN_EMAIL"),
        os.environ.get("AUTOSRE_ADMIN_PASSWORD"),
    )
    secret = os.environ.get("AUTOSRE_SESSION_SECRET")
    login = None
    if email and password:
        login = LoginConfig(
            email,
            password,
            secret.encode() if secret else secrets.token_bytes(32),
            guests=os.environ.get("AUTOSRE_GUESTS") == "1",
        )
    return create_app(
        build_store(postgres_dsn()),
        investigate,
        executor,
        cfg.tools.services,
        token=os.environ.get("AUTOSRE_API_TOKEN") or None,
        default_alert=default_alert,
        demo=demo,
        login=login,
        rate_per_minute=int(os.environ.get("AUTOSRE_RATE_PER_MINUTE") or 300),
        write_per_minute=int(os.environ.get("AUTOSRE_WRITE_PER_MINUTE") or 30),
        login_per_minute=int(os.environ.get("AUTOSRE_LOGIN_PER_MINUTE") or 8),
        max_queue=int(os.environ.get("AUTOSRE_MAX_QUEUE") or 5),
        max_streams=int(os.environ.get("AUTOSRE_MAX_STREAMS") or 40),
        trust_proxy=os.environ.get("AUTOSRE_TRUST_PROXY") == "1",
        cors_origins=[
            o.strip()
            for o in (os.environ.get("AUTOSRE_CORS_ORIGINS") or DEFAULT_CORS).split(",")
            if o.strip()
        ],
    )
