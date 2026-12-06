"""Thin wrapper over docker / docker compose so the engine can be tested with a fake."""

from __future__ import annotations

import subprocess
import time
from typing import Protocol

from .config import REPO_ROOT
from .workdir import Workdir

APP_SERVICES = ("inventory", "payments", "orders")


class Shell(Protocol):
    def run(self, cmd: list[str], *, input_text: str | None = None) -> str: ...


class SubprocessShell:
    def run(self, cmd: list[str], *, input_text: str | None = None) -> str:
        proc = subprocess.run(cmd, capture_output=True, text=True, input=input_text, cwd=REPO_ROOT)
        if proc.returncode != 0:
            raise RuntimeError(f"{' '.join(cmd[:4])}... failed: {proc.stderr.strip()[:500]}")
        return proc.stdout.strip()


class Runtime:
    def __init__(self, workdir: Workdir, shell: Shell | None = None) -> None:
        self.workdir = workdir
        self.shell: Shell = shell or SubprocessShell()

    def compose_cmd(self, *args: str) -> list[str]:
        cmd = ["docker", "compose"]
        if (REPO_ROOT / ".env").exists():
            cmd += ["--env-file", ".env"]
        cmd += ["--env-file", str(self.workdir.env_file)]
        cmd += ["-f", "docker-compose.yml", "-f", "docker-compose.chaos.yml"]
        cmd += ["--profile", "core", "--profile", "app", "--profile", "load"]
        return cmd + list(args)

    def recreate(self, *services: str) -> None:
        """Restart containers so they pick up new code (bind mount) or new env."""
        self.shell.run(self.compose_cmd("up", "-d", "--force-recreate", "--no-deps", *services))

    def container(self, service: str) -> str:
        return f"autosre-{service}-1"

    def is_chaos_mounted(self, service: str) -> bool:
        try:
            mounts = self.shell.run(
                [
                    "docker",
                    "inspect",
                    "-f",
                    "{{range .Mounts}}{{.Source}} {{end}}",
                    self.container(service),
                ]
            )
        except RuntimeError:
            return False
        return "chaos/workdir" in mounts

    def wait_healthy(self, service: str, timeout_s: float = 90) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            try:
                status = self.shell.run(
                    ["docker", "inspect", "-f", "{{.State.Health.Status}}", self.container(service)]
                )
            except RuntimeError:
                status = "missing"
            if status == "healthy":
                return
            time.sleep(2)
        raise TimeoutError(f"{service} not healthy after {timeout_s}s")

    def psql(self, sql: str) -> str:
        return self.shell.run(
            [
                "docker",
                "exec",
                "-i",
                "autosre-postgres-1",
                "psql",
                "-U",
                "autosre",
                "-d",
                "autosre",
                "-v",
                "ON_ERROR_STOP=1",
                "-tA",
            ],
            input_text=sql,
        )

    def start_load(self, users: int) -> bool:
        """Start Locust if it is not running. Returns True if we started it."""
        running = self.shell.run(
            ["docker", "ps", "-q", "--filter", f"name={self.container('loadgen')}"]
        )
        if running:
            return False
        cmd = self.compose_cmd("up", "-d", "loadgen")
        self.shell.run(["env", f"LOAD_USERS={users}", *cmd])
        return True

    def stop_load(self) -> None:
        self.shell.run(self.compose_cmd("stop", "-t", "2", "loadgen"))
