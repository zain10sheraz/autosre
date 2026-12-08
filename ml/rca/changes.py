"""Deploy / config-change evidence: "what changed recently, and where?"

The production deploy log records (time, service, kind, ref, summary) for every release, config
change and migration, and never says why a change was made or whether it broke anything. The
dataset collector did not snapshot that log per episode, so for the dataset the same entries are
rebuilt from the chaos engine's records. ONLY those fields are used; the failure type, cause and
fix class never reach the ranker.
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel

KIND_BY_INJECTOR: dict[str, Literal["code", "config", "migration"]] = {
    "patch": "code",
    "env": "config",
    "sql": "migration",
}


class ChangeEvent(BaseModel):
    ts: float
    service: str
    kind: Literal["code", "config", "migration"]
    ref: str
    summary: str


def _epoch(iso: str) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def events_from_truth(truth: dict[str, Any]) -> list[ChangeEvent]:
    """The deploy-log entries an episode produced: the release, and the later revert."""
    kind = KIND_BY_INJECTOR[truth["injector"]]
    note = truth.get("params", {}).get("release_note") or truth.get("description", "change")
    ref = str(truth.get("deploy_ref", "unknown"))
    events = [
        ChangeEvent(
            ts=_epoch(truth["injected_at"]),
            service=truth["service"],
            kind=kind,
            ref=ref,
            summary=note,
        )
    ]
    if truth.get("reverted_at"):
        events.append(
            ChangeEvent(
                ts=_epoch(truth["reverted_at"]),
                service=truth["service"],
                kind=kind,
                ref=ref,
                summary=f"revert: {note}",
            )
        )
    return events


def load_episode_changes(raw_dir: Path, episode_id: str) -> list[ChangeEvent]:
    path = raw_dir / episode_id / "truth.json"
    if not path.exists():
        return []
    truth = json.loads(path.read_text())
    if "injector" not in truth:  # normal-load episodes record no change
        return []
    return events_from_truth(truth)


def change_strength(
    events: list[ChangeEvent], service: str, t_end: float, lookback: float, decay: float
) -> float:
    """Evidence in [0, 1] that `service` changed shortly before `t_end` (exponentially decayed)."""
    total = 0.0
    for e in events:
        age = t_end - e.ts
        if e.service == service and 0 <= age <= lookback:
            total += math.exp(-age / decay)
    return min(1.0, total)


def decoy_events(
    rng: np.random.Generator, services: list[str], t_end: float, lookback: float, n: int
) -> list[ChangeEvent]:
    """Benign, unrelated deploys on random services, to stress-test change correlation."""
    return [
        ChangeEvent(
            ts=t_end - float(rng.uniform(0, lookback)),
            service=str(rng.choice(services)),
            kind="code",
            ref=f"decoy-{int(rng.integers(1_000_000)):06d}",
            summary="routine release",
        )
        for _ in range(n)
    ]
