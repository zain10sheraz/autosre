"""A throwaway clone of the production checkout where the Fixer prepares its change.

The clone carries the whole deploy history (including the bad commit), so a rollback is a real
`git revert` and a patch is a real diff. Production itself is never touched.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from agents.state import FixEdit

IDENTITY = {
    "GIT_AUTHOR_NAME": "AutoSRE",
    "GIT_AUTHOR_EMAIL": "autosre@users.noreply.github.com",
    "GIT_COMMITTER_NAME": "AutoSRE",
    "GIT_COMMITTER_EMAIL": "autosre@users.noreply.github.com",
}
SHA = re.compile(r"^[0-9a-f]{7,40}$")


class WorkspaceError(RuntimeError):
    pass


def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-") or "incident"


class Workspace:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.base_sha = ""
        self.branch = ""

    # ---------------------------------------------------------------------------- lifecycle
    @classmethod
    def clone(cls, source: Path, dest: Path, branch: str) -> Workspace:
        """Fresh clone of `source` (its current HEAD is the deployed state), on a new branch."""
        if dest.exists():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            ["git", "clone", "-q", "--no-hardlinks", str(source), str(dest)],
            capture_output=True,
            text=True,
            env={**os.environ, **IDENTITY},
        )
        if proc.returncode != 0:
            raise WorkspaceError(f"git clone failed: {proc.stderr.strip()}")
        ws = cls(dest)
        ws.base_sha = ws.git("rev-parse", "HEAD")
        ws.branch = branch
        ws.git("checkout", "-q", "-b", branch)
        return ws

    def git(self, *args: str) -> str:
        proc = subprocess.run(
            ["git", "-C", str(self.path), *args],
            capture_output=True,
            text=True,
            env={**os.environ, **IDENTITY},
        )
        if proc.returncode != 0:
            raise WorkspaceError(f"git {' '.join(args)} failed: {proc.stderr.strip()[:500]}")
        return proc.stdout.strip()

    # --------------------------------------------------------------------------------- reads
    def has_commit(self, ref: str) -> bool:
        if not SHA.match(ref):
            return False
        proc = subprocess.run(
            ["git", "-C", str(self.path), "cat-file", "-e", f"{ref}^{{commit}}"],
            capture_output=True,
        )
        return proc.returncode == 0

    def subject(self, ref: str) -> str:
        return self.git("log", "-1", "--format=%s", ref)

    def show(self, ref: str, max_chars: int = 5000) -> str:
        return self.git("show", "--format=%h %s%n", ref)[:max_chars]

    def files_in(self, ref: str) -> list[str]:
        return self.git("show", "--name-only", "--format=", ref).splitlines()

    def read(self, rel: str, max_chars: int = 6000) -> str:
        return self._resolve(rel).read_text()[:max_chars]

    # -------------------------------------------------------------------------------- changes
    def revert(self, ref: str) -> None:
        """git revert; a conflict aborts cleanly and is reported (a human must resolve it)."""
        if not self.has_commit(ref):
            raise WorkspaceError(f"{ref!r} is not a commit in the deployed checkout")
        try:
            self.git("revert", "--no-edit", ref)
        except WorkspaceError as exc:
            subprocess.run(["git", "-C", str(self.path), "revert", "--abort"], capture_output=True)
            raise WorkspaceError(f"revert of {ref} does not apply cleanly: {exc}") from exc

    def apply_edits(self, edits: list[FixEdit]) -> None:
        if not edits:
            raise WorkspaceError("the patch contains no edits")
        pending: dict[Path, str] = {}
        for edit in edits:
            target = self._resolve(edit.path)
            text = pending.get(target)
            if text is None:
                if not target.is_file():
                    raise WorkspaceError(f"{edit.path}: no such file")
                text = target.read_text()
            if not edit.old:
                raise WorkspaceError(f"{edit.path}: 'old' text is empty")
            count = text.count(edit.old)
            if count != 1:
                raise WorkspaceError(
                    f"{edit.path}: 'old' text must occur exactly once, found {count} times"
                )
            pending[target] = text.replace(edit.old, edit.new, 1)
        for target, text in pending.items():  # all edits validated: now write
            target.write_text(text)

    def commit(self, message: str) -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def head(self) -> str:
        return self.git("rev-parse", "HEAD")

    def diff(self) -> str:
        return self.git("diff", f"{self.base_sha}..HEAD")

    def changed_files(self) -> list[str]:
        return self.git("diff", "--name-only", f"{self.base_sha}..HEAD").splitlines()

    def changed_lines(self) -> int:
        total = 0
        for row in self.git("diff", "--numstat", f"{self.base_sha}..HEAD").splitlines():
            added, deleted, _ = row.split("\t", 2)
            total += (int(added) if added.isdigit() else 0) + (
                int(deleted) if deleted.isdigit() else 0
            )
        return total

    # ---------------------------------------------------------------------------------- guard
    def _resolve(self, rel: str) -> Path:
        """Inside the clone only: no absolute paths, no `..`, nothing under .git."""
        p = Path(rel)
        if p.is_absolute() or ".." in p.parts or ".git" in p.parts or not rel.strip():
            raise WorkspaceError(f"path not allowed: {rel!r}")
        target = (self.path / p).resolve()
        if not target.is_relative_to(self.path.resolve()):
            raise WorkspaceError(f"path escapes the workspace: {rel!r}")
        return target
