"""Data sources the tools read: deploy log, git repo, deploy-time config, ML ranker."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from ml.dataset.collect import series_name
from ml.dataset.config import DatasetConfig
from ml.detection.data import stationarize
from ml.rca.changes import ChangeEvent
from ml.rca.config import RcaConfig
from ml.rca.ranker import Candidate, Ranker

SHA = re.compile(r"^[0-9a-fA-F]{7,40}$")
STEPS, STEP_SECONDS = 12, 5  # one dataset window: 12 samples, 5 s apart


@dataclass(frozen=True)
class Deploy:
    ts: float
    service: str
    kind: str
    ref: str
    summary: str


class DeployLog:
    """The production audit trail: every release, config change and migration."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def all(self) -> list[Deploy]:
        if not self.path.exists():
            return []
        out = []
        from datetime import datetime

        for line in self.path.read_text().splitlines():
            if not line.strip():
                continue
            d = json.loads(line)
            ts = datetime.fromisoformat(d["ts"].replace("Z", "+00:00")).timestamp()
            out.append(Deploy(ts, d["service"], d["kind"], d["ref"], d["summary"]))
        return sorted(out, key=lambda d: d.ts)

    def recent(self, as_of: float, minutes: int, service: str | None = None) -> list[Deploy]:
        lo = as_of - minutes * 60
        return [
            d
            for d in self.all()
            if lo <= d.ts <= as_of and (service is None or d.service in (service, "all"))
        ]

    def change_events(
        self, as_of: float, services: list[str], minutes: int = 60
    ) -> list[ChangeEvent]:
        return [
            ChangeEvent(ts=d.ts, service=d.service, kind=d.kind, ref=d.ref, summary=d.summary)  # type: ignore[arg-type]
            for d in self.recent(as_of, minutes)
            if d.service in services
        ]


class GitRepo:
    def __init__(self, path: Path) -> None:
        self.path = path

    def show(self, ref: str, max_lines: int) -> str:
        if not SHA.match(ref):
            raise ValueError("ref must be a commit sha (7-40 hex characters)")
        proc = subprocess.run(
            ["git", "-C", str(self.path), "show", "--stat", "--patch", "--no-color", ref],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip()[:300] or "git show failed")
        lines = proc.stdout.splitlines()
        more = f"\n... [{len(lines) - max_lines} more lines]" if len(lines) > max_lines else ""
        return "\n".join(lines[:max_lines]) + more


class ConfigFile:
    """Deploy-time config overrides (KEY=VALUE per line), what a config repo would show."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def read(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        pairs = (ln.split("=", 1) for ln in self.path.read_text().splitlines() if "=" in ln)
        return {k.strip(): v.strip() for k, v in pairs if k.strip() and not k.startswith("#")}


class RankBackend:
    """The Day 7 root-cause ranker, fed from live Prometheus data."""

    def __init__(self, ranker: Ranker, dataset_cfg: DatasetConfig) -> None:
        self.ranker = ranker
        self.dataset_cfg = dataset_cfg

    @classmethod
    def load(cls, model_path: Path, rca_cfg: RcaConfig, dataset_cfg: DatasetConfig) -> RankBackend:
        return cls(Ranker.from_json(json.loads(model_path.read_text()), rca_cfg), dataset_cfg)

    def live_window(self, prom: Any, as_of: float) -> np.ndarray[Any, np.dtype[np.float32]]:
        """(steps, series) matrix in the ranker's series order, built from Prometheus.

        Series Prometheus does not return stay at their healthy baseline (neutral evidence),
        except counters/ratios defined as `absent: zero`, which are really zero.
        """
        names = self.ranker.baseline.series
        index = {n: i for i, n in enumerate(names)}
        # Snap to the step so Prometheus returns samples on exactly these timestamps.
        end = float(int(as_of // STEP_SECONDS) * STEP_SECONDS)
        grid = end - STEP_SECONDS * np.arange(STEPS - 1, -1, -1, dtype=np.float64)
        out = np.tile(self.ranker.baseline.mean, (STEPS, 1)).astype(np.float64)
        for spec in self.dataset_cfg.metrics:
            if spec.absent == "zero":
                for n, i in index.items():
                    if n.split("|", 1)[0] == spec.name:
                        out[:, i] = 0.0
            for s in prom.query_range(spec.expr, grid[0], grid[-1], STEP_SECONDS):
                i = index.get(series_name(spec.name, s.labels, spec.by), -1)
                if i < 0:
                    continue
                values = dict(s.points)
                col = [values.get(float(t), np.nan) for t in grid]
                if np.isnan(col).all():
                    continue
                filled = _ffill(np.array(col, dtype=np.float64), fallback=float(out[0, i]))
                out[:, i] = filled
        return out.astype(np.float32)

    def rank(self, prom: Any, deploys: DeployLog, as_of: float) -> list[Candidate]:
        window = self.live_window(prom, as_of)
        x = stationarize(window[None], names_of(self.ranker), STEP_SECONDS)[0]
        events = deploys.change_events(as_of, self.ranker.services)
        return self.ranker.rank(x, as_of, events)


def names_of(ranker: Ranker) -> list[str]:
    return ranker.baseline.series


def _ffill(
    values: np.ndarray[Any, np.dtype[np.float64]], fallback: float
) -> np.ndarray[Any, np.dtype[np.float64]]:
    out = values.copy()
    last = fallback
    for i, v in enumerate(out):
        if np.isnan(v):
            out[i] = last
        else:
            last = float(v)
    return out
