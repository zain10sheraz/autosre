"""Test doubles shared by the chaos tests (no Docker needed)."""

from __future__ import annotations

from pathlib import Path

from chaos.runtime import Runtime
from chaos.workdir import Workdir


class FakeShell:
    """Records commands; answers docker inspect like a healthy, bind-mounted container."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.sql: list[str] = []
        self.mounted = True

    def run(self, cmd: list[str], *, input_text: str | None = None) -> str:
        self.calls.append(cmd)
        if input_text is not None and "psql" in cmd:
            self.sql.append(input_text)
        if cmd[:2] == ["docker", "inspect"]:
            if "Health" in cmd[3]:
                return "healthy"
            return "/x/chaos/workdir/shoplite" if self.mounted else ""
        return ""

    def recreated(self) -> list[str]:
        """Services passed to `up --force-recreate`, in call order."""
        out: list[str] = []
        for cmd in self.calls:
            if "--force-recreate" in cmd:
                out += cmd[cmd.index("--no-deps") + 1 :]
        return out


def make_source(root: Path) -> Path:
    src = root / "victim-app"
    (src / "inventory" / "app").mkdir(parents=True)
    (src / "inventory" / "app" / "main.py").write_text("print('v1')\n")
    return src


def make_runtime(root: Path) -> tuple[Workdir, Runtime, FakeShell]:
    workdir = Workdir(root / "workdir", make_source(root))
    workdir.ensure()
    shell = FakeShell()
    return workdir, Runtime(workdir, shell), shell
