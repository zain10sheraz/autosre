"""Typed config for the root-cause ranker (configs/rca.yaml)."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "configs" / "rca.yaml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AnomalyCfg(_Strict):
    z_clip: float = Field(gt=0)
    std_floor_rel: float = Field(ge=0)
    std_floor_abs: float = Field(gt=0)
    top_k: int = Field(ge=1)
    tau: float = Field(gt=0)


class PropagationCfg(_Strict):
    alpha: float = Field(gt=0, lt=1)
    retain: float = Field(ge=0)
    epsilon: float = Field(ge=0)


class ChangesCfg(_Strict):
    lookback_seconds: float = Field(gt=0)
    decay_seconds: float = Field(gt=0)
    boost: float = Field(ge=0)


class TuningCfg(_Strict):
    top_k: list[int]
    tau: list[float]
    retain: list[float]
    boost: list[float]


class DecoyCfg(_Strict):
    per_window: int = Field(ge=0)


class RcaConfig(_Strict):
    data_dir: Path
    raw_dir: Path
    seed: int
    anomaly: AnomalyCfg
    propagation: PropagationCfg
    changes: ChangesCfg
    tuning: TuningCfg
    decoys: DecoyCfg


def load_config(path: Path | None = None) -> RcaConfig:
    return RcaConfig.model_validate(yaml.safe_load((path or DEFAULT_PATH).read_text()))
