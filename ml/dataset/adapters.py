"""Glue between the collector's ports and the real chaos engine / Docker."""

from __future__ import annotations

from chaos.engine import ChaosEngine
from chaos.runtime import Runtime
from chaos.truth import GroundTruth, active_run


class ChaosAdapter:
    def __init__(self, engine: ChaosEngine) -> None:
        self.engine = engine

    def inject(self, failure_type: str) -> GroundTruth:
        return self.engine.inject(failure_type)

    def revert(self) -> GroundTruth:
        return self.engine.revert()

    def has_active(self) -> bool:
        return active_run(self.engine.runs_dir) is not None


class DockerLoad:
    """Recreates the Locust container when the requested user count changes."""

    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime
        self.current: int | None = None

    def ensure_users(self, users: int) -> None:
        if self.current == users:
            return
        cmd = self.runtime.compose_cmd("up", "-d", "--force-recreate", "loadgen")
        self.runtime.shell.run(["env", f"LOAD_USERS={users}", *cmd])
        self.current = users
