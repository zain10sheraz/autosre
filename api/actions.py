"""What approving an incident actually does.

Only three things can happen, and only after a human approves:
- `publish_pr`: push the already tested fix branch and open a pull request (never merges);
- `restart`: restart one allow-listed service with docker compose;
- `manual`: config changes and migrations are recorded for a human to apply. AutoSRE has no
  executor for them, and pretending otherwise would be unsafe.
"""

from __future__ import annotations

import logging
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from agents.fix.guardrails import CODE_KINDS
from agents.fix.publish import Publisher, PublishError
from agents.nodes.fix_nodes import pr_body
from agents.state import IncidentState
from api.models import ActionKind

log = logging.getLogger("autosre.api")
APPROVABLE = ("needs_approval", "fix_ready")


class NotApprovable(Exception):
    """The incident is not in a state where a decision makes sense (maps to HTTP 409)."""


@dataclass
class ActionPlan:
    kind: ActionKind
    description: str


class Executor(Protocol):
    def publish_pr(self, state: IncidentState) -> str: ...
    def restart(self, service: str) -> str: ...


def plan_action(state: IncidentState, services: list[str]) -> ActionPlan:
    """What approval would do. Raises NotApprovable if nothing is waiting for a decision."""
    f, d = state.fix, state.diagnosis
    if state.status not in APPROVABLE or f is None or d is None:
        raise NotApprovable(f"nothing to approve (status: {state.status})")
    if f.error:
        raise NotApprovable(f"the fix could not be produced: {f.error[:200]}")
    kind = f.plan.kind
    if kind in CODE_KINDS:
        if not (f.workspace and f.base_sha and f.head_sha):
            raise NotApprovable("the fix has no commits to publish")
        return ActionPlan("publish_pr", f"open a pull request: {f.plan.description}")
    if kind == "restart":
        if f.plan.service not in services:
            raise NotApprovable(f"{f.plan.service!r} is not a known service")
        return ActionPlan("restart", f"restart {f.plan.service}")
    return ActionPlan("manual", f"{kind}: {f.plan.description}")


class DockerExecutor:
    """The real thing: GitHub for pull requests, docker compose for restarts."""

    def __init__(self, publisher: Publisher | None, repo_root: Path, services: list[str]) -> None:
        self.publisher, self.repo_root, self.services = publisher, repo_root, services

    def publish_pr(self, state: IncidentState) -> str:
        f = state.fix
        assert f is not None
        if self.publisher is None:
            raise PublishError("no GITHUB_TOKEN / GITHUB_FIX_REPO set, so no PR can be opened")
        pr = self.publisher.publish(
            f, state.alert.id, f"[AutoSRE] {f.plan.description}"[:200], pr_body(state)
        )
        return pr.url or "pull request opened"

    def restart(self, service: str) -> str:
        if service not in self.services:  # the allow-list is checked again at the point of use
            raise ValueError(f"{service!r} is not a known service")
        proc = subprocess.run(
            ["docker", "compose", "--profile", "app", "restart", service],
            cwd=self.repo_root,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"restart failed: {proc.stderr.strip()[-300:]}")
        return f"restarted {service}"
