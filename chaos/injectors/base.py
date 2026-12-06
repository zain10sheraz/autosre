"""Injector contract. Three mechanisms (patch, env, sql) cover the six failure types;
what differs per failure type lives in configs/chaos.yaml."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from ..config import FailureSpec
from ..runtime import Runtime
from ..workdir import Workdir


@dataclass
class Context:
    workdir: Workdir
    runtime: Runtime


@dataclass
class InjectResult:
    deploy_ref: str | None  # commit sha / config version that introduced the fault
    state: dict[str, Any]  # everything revert() needs, persisted in truth.json


class Injector(ABC):
    def __init__(self, spec: FailureSpec, ctx: Context) -> None:
        self.spec = spec
        self.ctx = ctx

    @abstractmethod
    def inject(self) -> InjectResult:
        """Make the fault live. Must return only once the service has picked it up."""

    @abstractmethod
    def revert(self, state: dict[str, Any]) -> None:
        """Restore the exact pre-injection behaviour."""
