"""Typed view of configs/dataset.yaml."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = REPO_ROOT / "configs" / "dataset.yaml"
RAW_DIR = REPO_ROOT / "data" / "raw"
PROCESSED_DIR = REPO_ROOT / "data" / "processed"


class Endpoints(BaseModel):
    prometheus: str
    loki: str


class CollectConfig(BaseModel):
    chaos_episodes_per_type: int = 3
    normal_episodes: int = 3
    normal_users: list[int] = Field(default_factory=lambda: [10])
    load_users: int = 10
    pre_seconds: int = 60
    hold_seconds: int = 120
    hold_overrides: dict[str, int] = Field(default_factory=dict)
    post_seconds: int = 60
    normal_seconds: int = 360
    cooldown_seconds: int = 30
    baseline_wait_seconds: int = 150
    baseline_max_error_ratio: float = 0.02
    max_clock_skew_seconds: float = 15

    def hold_for(self, failure_type: str) -> int:
        return self.hold_overrides.get(failure_type, self.hold_seconds)


class WindowConfig(BaseModel):
    length_seconds: int = 60
    stride_seconds: int = 10
    min_fault_fraction: float = 0.5
    recovery_seconds: int = 45
    transition_label: str = "transition"


class SplitConfig(BaseModel):
    chaos: dict[int, str]
    normal: dict[int, str]


class MetricSpec(BaseModel):
    name: str
    expr: str
    by: list[str]
    # What a missing sample means: Prometheus returns nothing for a rate/ratio with no events
    # (e.g. no 5xx at all), which is "zero", but for a latency with no requests it is unknown.
    absent: Literal["zero", "nan"] = "nan"


class LogConfig(BaseModel):
    services: list[str]
    page_seconds: int = 30
    limit: int = 5000


class ValidationConfig(BaseModel):
    warmup_seconds: int = 15
    min_z: float = 3.0


class DatasetConfig(BaseModel):
    endpoints: Endpoints
    step_seconds: int = 5
    collect: CollectConfig
    windows: WindowConfig
    splits: SplitConfig
    expected_signals: dict[str, list[str]] = Field(default_factory=dict)
    validation: ValidationConfig = Field(default_factory=ValidationConfig)
    metrics: list[MetricSpec]
    logs: LogConfig

    @property
    def samples_per_window(self) -> int:
        return self.windows.length_seconds // self.step_seconds


def load_config(path: Path = DEFAULT_CONFIG) -> DatasetConfig:
    return DatasetConfig.model_validate(yaml.safe_load(path.read_text()))
