"""The 'production' checkout the containers run: a git repo with a deploy history.

Code failures are real commits here (so there is a real `git diff` to investigate and a
real `git revert` to fix). Config failures change chaos.env. Every change is appended to
deploys.jsonl, the audit trail agents read to answer "what changed recently?".
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import REPO_ROOT

GIT_ENV = {
    "GIT_AUTHOR_NAME": "shoplite-deploy",
    "GIT_AUTHOR_EMAIL": "deploy@shoplite.local",
    "GIT_COMMITTER_NAME": "shoplite-deploy",
    "GIT_COMMITTER_EMAIL": "deploy@shoplite.local",
}
IGNORED = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache")


class WorkdirError(RuntimeError):
    pass


class Workdir:
    def __init__(self, root: Path | None = None, source: Path = REPO_ROOT / "victim-app") -> None:
        self.root = root or REPO_ROOT / "chaos" / "workdir"
        self.source = source
        self.repo = self.root / "shoplite"
        self.env_file = self.root / "chaos.env"
        self.deploy_log = self.root / "deploys.jsonl"
        self._baseline_marker = self.root / ".baseline"

    # --- git helpers -------------------------------------------------------------------
    def git(self, *args: str, input_text: str | None = None) -> str:
        proc = subprocess.run(
            ["git", "-C", str(self.repo), *args],
            capture_output=True,
            text=True,
            input=input_text,
            env={**_clean_env(), **GIT_ENV},
        )
        if proc.returncode != 0:
            raise WorkdirError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
        return proc.stdout.strip()

    def head(self) -> str:
        return self.git("rev-parse", "--short", "HEAD")

    def log(self, count: int = 5) -> list[str]:
        return self.git("log", f"-{count}", "--format=%h %s").splitlines()

    # --- lifecycle -----------------------------------------------------------------------
    def source_hash(self) -> str:
        digest = hashlib.sha256()
        for path in sorted(self.source.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
                digest.update(str(path.relative_to(self.source)).encode())
                digest.update(path.read_bytes())
        return digest.hexdigest()

    def ensure(self, allow_reset: bool = True) -> bool:
        """Create the checkout from victim-app, or rebuild it if victim-app changed.

        A rebuild is refused while a chaos run is active (allow_reset=False) because it
        would erase the evidence of the live incident.

        Returns True if the checkout was (re)built. Running containers then hold a bind
        mount on the deleted directory and must be recreated.
        """
        current = self.source_hash()
        if self.repo.exists() and self._baseline_marker.read_text().strip() == current:
            return False
        if self.repo.exists():
            if not allow_reset:
                raise WorkdirError("victim-app changed while a chaos run is active")
            shutil.rmtree(self.repo)
        self.root.mkdir(parents=True, exist_ok=True)
        shutil.copytree(self.source, self.repo, ignore=IGNORED)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q", "-b", "main"], check=True)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "chore: baseline release v1.0.0")
        self._baseline_marker.write_text(current + "\n")
        self.env_file.write_text("")
        self.deploy_log.write_text("")
        self.record_deploy("all", "code", self.head(), "baseline release v1.0.0")
        return True

    # --- code deploys --------------------------------------------------------------------
    def apply_patch(self, patch: Path, message: str) -> str:
        self.git("apply", "--index", str(patch.resolve()))
        self.git("commit", "-q", "-m", message)
        return self.head()

    def is_reverted(self, sha: str) -> bool:
        """True if a later commit already reverts `sha` (e.g. an interrupted rollback)."""
        full = self.git("rev-parse", sha)
        found = self.git(
            "log", "--format=%H", "--fixed-strings", f"--grep=This reverts commit {full}"
        )
        return bool(found)

    def revert_commit(self, sha: str) -> str:
        """git revert, idempotent: reverting an already-reverted commit is a no-op."""
        if not self.is_reverted(sha):
            self.git("revert", "--no-edit", sha)
        return self.head()

    def diff(self, sha: str) -> str:
        return self.git("show", "--format=%h %s", sha)

    # --- config deploys ------------------------------------------------------------------
    def read_env(self) -> dict[str, str]:
        values: dict[str, str] = {}
        if self.env_file.exists():
            for line in self.env_file.read_text().splitlines():
                if "=" in line and not line.startswith("#"):
                    key, _, value = line.partition("=")
                    values[key] = value
        return values

    def write_env(self, values: dict[str, str]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        body = "".join(f"{k}={v}\n" for k, v in sorted(values.items()))
        self.env_file.write_text(body)

    def config_version(self) -> str:
        return hashlib.sha256(self.env_file.read_bytes()).hexdigest()[:7]

    # --- audit trail ---------------------------------------------------------------------
    def record_deploy(self, service: str, kind: str, ref: str, summary: str) -> None:
        entry: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(timespec="seconds"),
            "service": service,
            "kind": kind,
            "ref": ref,
            "summary": summary,
        }
        with self.deploy_log.open("a") as fh:
            fh.write(json.dumps(entry) + "\n")

    def deploys(self, limit: int = 10) -> list[dict[str, Any]]:
        if not self.deploy_log.exists():
            return []
        lines = [ln for ln in self.deploy_log.read_text().splitlines() if ln.strip()]
        return [json.loads(ln) for ln in lines[-limit:]]


def _clean_env() -> dict[str, str]:
    import os

    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
