"""Typed view of configs/chaos.yaml."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = REPO_ROOT / "configs" / "chaos.yaml"

Service = Literal["orders", "payments", "inventory"]
FixClass = Literal["rollback", "config_change", "migration", "code_patch"]
Mechanism = Literal["patch", "env", "sql"]


class FailureSpec(BaseModel):
    target: Service
    description: str
    fix_class: FixClass
    injector: Mechanism
    cause: str  # the human-readable root cause the Investigator should reach
    params: dict[str, Any] = Field(default_factory=dict)


class Defaults(BaseModel):
    duration_seconds: int = 300
    load_users: int = 20


class ChaosConfig(BaseModel):
    failures: dict[str, FailureSpec]
    defaults: Defaults = Field(default_factory=Defaults)

    def spec(self, failure_type: str) -> FailureSpec:
        try:
            return self.failures[failure_type]
        except KeyError:
            known = ", ".join(sorted(self.failures))
            raise KeyError(f"unknown failure type '{failure_type}' (known: {known})") from None


def load_config(path: Path = DEFAULT_CONFIG) -> ChaosConfig:
    return ChaosConfig.model_validate(yaml.safe_load(path.read_text()))
