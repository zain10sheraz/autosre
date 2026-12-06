"""Orchestrates one chaos run: inject -> (incident is live) -> revert, with ground truth."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from .config import ChaosConfig
from .injectors import Context, make_injector
from .runtime import APP_SERVICES, Runtime
from .truth import RUNS_DIR, GroundTruth, active_run, load_truth, new_run_id
from .workdir import Workdir

log = logging.getLogger("chaos")


class ChaosError(RuntimeError):
    pass


def _utcnow() -> datetime:
    return datetime.now(UTC)


class ChaosEngine:
    def __init__(
        self,
        config: ChaosConfig,
        workdir: Workdir,
        runtime: Runtime,
        runs_dir: Path = RUNS_DIR,
        now: Callable[[], datetime] = _utcnow,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config, self.workdir, self.runtime = config, workdir, runtime
        self.runs_dir, self.now, self.sleep = runs_dir, now, sleep
        self.ctx = Context(workdir, runtime)

    def _ensure_chaos_mode(self, rebuilt: bool) -> None:
        """Containers must run the bind-mounted workdir code, not the baked-in image code."""
        stale = [s for s in APP_SERVICES if rebuilt or not self.runtime.is_chaos_mounted(s)]
        if stale:
            log.info("switching to chaos mode: %s", stale)
            self.runtime.recreate(*stale)
        for service in APP_SERVICES:
            self.runtime.wait_healthy(service)

    def inject(self, failure_type: str) -> GroundTruth:
        spec = self.config.spec(failure_type)
        if (current := active_run(self.runs_dir)) is not None:
            raise ChaosError(f"run {current.run_id} is still active; revert it first")
        rebuilt = self.workdir.ensure()
        self._ensure_chaos_mode(rebuilt)
        result = make_injector(spec, self.ctx).inject()
        truth = GroundTruth(
            run_id=new_run_id(failure_type, self.now()),
            failure_type=failure_type,
            service=spec.target,
            cause=spec.cause,
            description=spec.description,
            fix_class=spec.fix_class,
            injector=spec.injector,
            injected_at=self.now(),  # the moment the fault is live
            deploy_ref=result.deploy_ref,
            params=spec.params,
            state=result.state,
        )
        truth.save(self.runs_dir)
        return truth

    def revert(self, run_id: str | None = None) -> GroundTruth:
        truth = load_truth(run_id, self.runs_dir) if run_id else active_run(self.runs_dir)
        if truth is None:
            raise ChaosError("no active chaos run to revert")
        if not truth.active:
            raise ChaosError(f"run {truth.run_id} was already reverted")
        spec = self.config.spec(truth.failure_type)
        make_injector(spec, self.ctx).revert(truth.state)
        truth.reverted_at = self.now()
        truth.save(self.runs_dir)
        return truth

    def run(
        self, failure_type: str, duration_s: int | None = None, users: int | None = None
    ) -> GroundTruth:
        """Inject, hold the incident for duration_s under load, then revert."""
        duration = duration_s or self.config.defaults.duration_seconds
        started_load = self.runtime.start_load(users or self.config.defaults.load_users)
        truth = self.inject(failure_type)
        try:
            self.sleep(duration)
        finally:
            truth = self.revert(truth.run_id)
            if started_load:
                self.runtime.stop_load()
        return truth
