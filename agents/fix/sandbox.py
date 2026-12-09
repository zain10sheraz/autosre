"""Run a proposed fix's tests in a throwaway container.

The code under test was written by an LLM, so it never runs on the host: no network, read-only
filesystem, no capabilities, 256 MB, a hard timeout. The workspace is mounted read-only.
"""

from __future__ import annotations

import logging
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from agents.config import REPO_ROOT, SandboxCfg
from agents.state import TestRun

log = logging.getLogger("autosre.sandbox")

# (argv, timeout seconds) -> (exit code, combined output)
Runner = Callable[[list[str], int], tuple[int, str]]


def _run(argv: list[str], timeout: int) -> tuple[int, str]:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        return 124, f"timed out after {timeout}s\n{out}"
    return proc.returncode, proc.stdout + proc.stderr


def clean_output(out: str, limit: int = 3000) -> str:
    """What the Fixer is told about a failing run.

    The app under test prints one JSON request-log line per HTTP call, and those landed at the
    end of the output, so the last N characters were log noise and the failed assertion was
    cut off (seen live: the Fixer retried blind). Drop the log lines, then start at pytest's
    failure section when there is one.
    """
    lines = [ln for ln in out.splitlines() if not ln.lstrip().startswith('{"ts"')]
    text = "\n".join(lines)
    start = text.find(" FAILURES ")
    if start != -1:
        text = text[text.rfind("\n", 0, start) + 1 :]
    return text[-limit:]


class Sandbox:
    def __init__(self, cfg: SandboxCfg, runner: Runner = _run) -> None:
        self.cfg = cfg
        self._run = runner
        self._image_ready = False

    def ensure_image(self) -> None:
        if self._image_ready:
            return
        code, _ = self._run(["docker", "image", "inspect", self.cfg.image], 60)
        if code != 0:
            log.info("building sandbox image %s (one-off, ~1-2 min)", self.cfg.image)
            ctx = REPO_ROOT / self.cfg.build_context
            code, out = self._run(
                [
                    "docker",
                    "build",
                    "-q",
                    "-t",
                    self.cfg.image,
                    "-f",
                    str(REPO_ROOT / self.cfg.dockerfile),
                    str(ctx),
                ],
                600,
            )
            if code != 0:
                raise RuntimeError(f"sandbox image build failed: {out[-500:]}")
        self._image_ready = True

    def command(self, workspace: Path) -> list[str]:
        c = self.cfg
        return [
            "docker", "run", "--rm",
            "--network", "none",
            "--memory", c.memory, "--memory-swap", c.memory,
            "--cpus", str(c.cpus),
            "--pids-limit", "256",
            "--read-only", "--tmpfs", "/tmp:rw,size=64m",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "-v", f"{workspace}:/work:ro",
            "-e", "PYTHONPATH=/work/common",
            c.image,
            "python", "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", c.tests_path,
        ]  # fmt: skip

    def run_tests(self, workspace: Path) -> TestRun:
        try:
            self.ensure_image()
        except RuntimeError as exc:
            return TestRun(ran=False, passed=False, output=str(exc))
        start = time.perf_counter()
        code, out = self._run(self.command(workspace), self.cfg.timeout_s)
        return TestRun(
            ran=True,
            passed=code == 0,
            output=clean_output(out),
            duration_s=round(time.perf_counter() - start, 1),
        )
