"""Demo controls: inject / revert a chaos fault from the console (off unless AUTOSRE_DEMO=1).

The chaos engine only ever touches the local ShopLite stack and a git checkout under
chaos/workdir; the API endpoints that use this still need the bearer token.
"""

from __future__ import annotations

import threading
from typing import Protocol


class DemoControl(Protocol):
    def types(self) -> list[str]: ...
    def inject(self, failure_type: str) -> str: ...
    def revert(self) -> str: ...


class ChaosDemo:
    """One fault at a time, with steady load so the fault shows up in the metrics."""

    def __init__(self, engine: object) -> None:
        self.engine = engine
        self.active: str | None = None
        self.started_load = False
        self.lock = threading.Lock()

    def types(self) -> list[str]:
        return list(self.engine.config.failures)  # type: ignore[attr-defined]

    def inject(self, failure_type: str) -> str:
        with self.lock:
            if self.active:
                raise RuntimeError("a fault is already active: revert it first")
            if failure_type not in self.types():
                raise ValueError(f"unknown failure type {failure_type!r}")
            self.started_load = bool(self.engine.runtime.start_load(10))  # type: ignore[attr-defined]
            truth = self.engine.inject(failure_type)  # type: ignore[attr-defined]
            self.active = truth.run_id
            return f"injected {failure_type} ({truth.run_id}); wait ~90 s, then press Investigate"

    def revert(self) -> str:
        with self.lock:
            if not self.active:
                return "no active fault"
            self.engine.revert(self.active)  # type: ignore[attr-defined]
            if self.started_load:
                self.engine.runtime.stop_load()  # type: ignore[attr-defined]
            done, self.active = self.active, None
            return f"reverted {done}"
