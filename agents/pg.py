"""Where the compose Postgres is (shared by incident memory and the API store)."""

from __future__ import annotations

import os


def postgres_dsn() -> str:
    return "postgresql://{u}:{p}@{h}:{port}/{d}".format(
        u=os.environ.get("POSTGRES_USER", "autosre"),
        p=os.environ.get("POSTGRES_PASSWORD", "autosre"),
        h=os.environ.get("POSTGRES_HOST", "localhost"),
        port=os.environ.get("POSTGRES_PORT", "5432"),
        d=os.environ.get("POSTGRES_DB", "autosre"),
    )
