"""Ground truth for a chaos run: what was broken, where, why, and when.

Written to bench/runs/<run_id>/truth.json. Agents never read this file; only the
dataset builder and the benchmark scorer do.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from .config import REPO_ROOT, FixClass, Mechanism, Service

RUNS_DIR = REPO_ROOT / "bench" / "runs"


class GroundTruth(BaseModel):
    run_id: str
    failure_type: str
    service: Service
    cause: str
    description: str
    fix_class: FixClass
    injector: Mechanism
    injected_at: datetime
    reverted_at: datetime | None = None
    deploy_ref: str | None = None  # commit sha or config version that introduced the fault
    params: dict[str, Any] = Field(default_factory=dict)
    state: dict[str, Any] = Field(default_factory=dict)  # what revert needs to undo the change

    @property
    def active(self) -> bool:
        return self.reverted_at is None

    def path(self, runs_dir: Path = RUNS_DIR) -> Path:
        return runs_dir / self.run_id / "truth.json"

    def save(self, runs_dir: Path = RUNS_DIR) -> Path:
        target = self.path(runs_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.model_dump_json(indent=2) + "\n")
        return target


def new_run_id(failure_type: str, now: datetime | None = None) -> str:
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%S")
    return f"{stamp}-{failure_type}"


def load_truth(run_id: str, runs_dir: Path = RUNS_DIR) -> GroundTruth:
    return GroundTruth.model_validate_json((runs_dir / run_id / "truth.json").read_text())


def all_runs(runs_dir: Path = RUNS_DIR) -> list[GroundTruth]:
    if not runs_dir.exists():
        return []
    files = sorted(runs_dir.glob("*/truth.json"))
    return [GroundTruth.model_validate_json(f.read_text()) for f in files]


def active_run(runs_dir: Path = RUNS_DIR) -> GroundTruth | None:
    active = [t for t in all_runs(runs_dir) if t.active]
    return active[-1] if active else None
