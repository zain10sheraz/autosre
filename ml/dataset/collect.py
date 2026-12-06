"""Record labelled episodes from the live stack into data/raw/<episode_id>/.

An episode is one continuous recording: healthy traffic, (for chaos episodes) a fault that is
injected, held and reverted, then recovery. Everything the windows builder needs is written
there: metrics.parquet, logs.jsonl.gz, truth.json and meta.json. meta.json is written last,
so a directory without it is an unfinished episode and is redone on the next run.
"""

from __future__ import annotations

import gzip
import json
import logging
import math
import shutil
import time as _time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import pandas as pd

from chaos.truth import GroundTruth

from .config import DatasetConfig
from .episodes import Episode
from .sources import LokiClient, PromClient

log = logging.getLogger("dataset")
INGEST_DELAY_S = 10  # let Alloy/Prometheus deliver the last samples before exporting


class EpisodeSuspendedError(RuntimeError):
    """Wall clock and monotonic clock disagree: the laptop slept mid-episode."""


class BaselineNotCalmError(RuntimeError):
    pass


class ChaosPort(Protocol):
    def inject(self, failure_type: str) -> GroundTruth: ...
    def revert(self) -> GroundTruth: ...
    def has_active(self) -> bool: ...


class LoadPort(Protocol):
    def ensure_users(self, users: int) -> None: ...


@dataclass
class Clock:
    now: Callable[[], float] = _time.time
    mono: Callable[[], float] = _time.monotonic
    sleep: Callable[[float], None] = _time.sleep


@dataclass
class Report:
    done: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)


def series_name(metric: str, labels: dict[str, str], by: list[str]) -> str:
    return "|".join([metric, *(labels.get(b, "") for b in by)])


def is_complete(episode_dir: Path) -> bool:
    meta = episode_dir / "meta.json"
    return meta.exists() and json.loads(meta.read_text()).get("status") == "complete"


class Collector:
    def __init__(
        self,
        cfg: DatasetConfig,
        raw_dir: Path,
        chaos: ChaosPort,
        load: LoadPort,
        prom: PromClient,
        loki: LokiClient,
        clock: Clock | None = None,
    ) -> None:
        self.cfg, self.raw_dir = cfg, raw_dir
        self.chaos, self.load, self.prom, self.loki = chaos, load, prom, loki
        self.clock = clock or Clock()

    # --- orchestration -----------------------------------------------------------------
    def collect_all(
        self, episodes: list[Episode], only: set[str] | None = None, force: bool = False
    ) -> Report:
        report = Report()
        for ep in episodes:
            if only and ep.id not in only:
                continue
            if is_complete(self.raw_dir / ep.id) and not force:
                report.skipped.append(ep.id)
                continue
            for attempt in (1, 2, 3):
                try:
                    self.run_episode(ep)
                    report.done.append(ep.id)
                    break
                except EpisodeSuspendedError as exc:
                    log.warning("%s attempt %d discarded: %s", ep.id, attempt, exc)
                    report.failed[ep.id] = str(exc)
                except Exception as exc:  # keep going: one bad episode must not stop the run
                    log.exception("%s failed", ep.id)
                    report.failed[ep.id] = f"{type(exc).__name__}: {exc}"
                    break
            else:
                continue
            if ep.id in report.done:
                report.failed.pop(ep.id, None)
        return report

    # --- one episode ---------------------------------------------------------------------
    def run_episode(self, ep: Episode) -> Path:
        cc, clock = self.cfg.collect, self.clock
        out = self.raw_dir / ep.id
        if out.exists():
            shutil.rmtree(out)  # unfinished earlier attempt
        self.load.ensure_users(ep.users)
        self._wait_calm()

        t0, m0 = clock.now(), clock.mono()
        truth: GroundTruth | None = None
        try:
            if ep.kind == "chaos":
                assert ep.failure_type is not None
                clock.sleep(cc.pre_seconds)
                truth = self.chaos.inject(ep.failure_type)
                clock.sleep(cc.hold_for(ep.failure_type))
                truth = self.chaos.revert()
                clock.sleep(cc.post_seconds)
            else:
                clock.sleep(cc.normal_seconds)
        finally:
            if self.chaos.has_active():  # never leave a fault behind, even on error
                truth = self.chaos.revert()
        t1, m1 = clock.now(), clock.mono()

        skew = abs((t1 - t0) - (m1 - m0))
        if skew > cc.max_clock_skew_seconds:
            raise EpisodeSuspendedError(f"{ep.id}: clocks diverged by {skew:.0f}s (laptop slept?)")

        clock.sleep(INGEST_DELAY_S)
        self._export(ep, out, t0, t1, truth)
        clock.sleep(cc.cooldown_seconds)
        return out

    def _wait_calm(self) -> None:
        cc, clock = self.cfg.collect, self.clock
        deadline = clock.mono() + cc.baseline_wait_seconds
        while True:
            rate = self.prom.instant('service:http_requests:rate30s{service="orders"}')
            err = self.prom.instant('service:http_errors:ratio30s{service="orders"}')
            if (
                rate is not None
                and rate > 1
                and (err is None or err <= cc.baseline_max_error_ratio)
            ):
                return
            if clock.mono() > deadline:
                raise BaselineNotCalmError(f"baseline not calm (rate={rate}, err={err})")
            clock.sleep(5)

    # --- export --------------------------------------------------------------------------
    def _export(
        self, ep: Episode, out: Path, t0: float, t1: float, truth: GroundTruth | None
    ) -> None:
        step = self.cfg.step_seconds
        start = math.floor(t0 / step) * step
        rows: list[tuple[str, float, float]] = []
        for spec in self.cfg.metrics:
            for s in self.prom.query_range(spec.expr, start, t1, step):
                name = series_name(spec.name, s.labels, spec.by)
                rows.extend((name, ts, val) for ts, val in s.points)
        metrics = pd.DataFrame(rows, columns=["series", "ts", "value"])

        log_rows: list[dict[str, object]] = []
        for service in self.cfg.logs.services:
            lines = self.loki.paged(
                f'{{service="{service}"}}',
                start,
                t1,
                self.cfg.logs.page_seconds,
                self.cfg.logs.limit,
            )
            log_rows.extend(
                {"ts_ns": x.ts_ns, "service": x.service, "level": x.level, "line": x.line}
                for x in lines
            )

        out.mkdir(parents=True)
        metrics.to_parquet(out / "metrics.parquet", index=False)
        with gzip.open(out / "logs.jsonl.gz", "wt") as fh:
            for row in log_rows:
                fh.write(json.dumps(row) + "\n")
        truth_doc = (
            json.loads(truth.model_dump_json())
            if truth is not None
            else {"failure_type": None, "service": None}
        )
        (out / "truth.json").write_text(json.dumps(truth_doc, indent=2) + "\n")

        meta = {
            "status": "complete",
            "episode": ep.model_dump(),
            "t_start": start,
            "t_end": t1,
            "step_seconds": step,
            "injected_at": truth.injected_at.timestamp() if truth else None,
            "reverted_at": truth.reverted_at.timestamp() if truth and truth.reverted_at else None,
            "series": int(metrics["series"].nunique()) if len(metrics) else 0,
            "log_lines": len(log_rows),
            "collected_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        tmp = out / "meta.json.tmp"
        tmp.write_text(json.dumps(meta, indent=2) + "\n")
        tmp.replace(out / "meta.json")  # completeness marker, written last
