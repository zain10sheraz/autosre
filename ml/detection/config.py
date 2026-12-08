"""Typed config for the detection models (configs/detection.yaml)."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "configs" / "detection.yaml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ThresholdCfg(_Strict):
    folds: int = Field(ge=2)


class IsolationForestCfg(_Strict):
    n_estimators: int = Field(gt=0)
    max_samples: str | int = "auto"


class LSTMCfg(_Strict):
    hidden: int = Field(gt=0)
    latent: int = Field(gt=0)
    epochs: int = Field(gt=0)
    batch_size: int = Field(gt=0)
    lr: float = Field(gt=0)
    weight_decay: float = Field(ge=0)
    clip_z: float = Field(gt=0)
    top_k_series: int = Field(gt=0)
    torch_threads: int = Field(gt=0)


class LogPatternCfg(_Strict):
    sim_th: float = Field(gt=0, le=1)
    depth: int = Field(ge=3)
    min_count: int = Field(ge=1)


class MlflowCfg(_Strict):
    tracking_uri: str
    experiment: str
    registered_model: str


class DetectionConfig(_Strict):
    data_dir: Path
    seed: int
    threshold: ThresholdCfg
    isolation_forest: IsolationForestCfg
    lstm_autoencoder: LSTMCfg
    log_patterns: LogPatternCfg
    mlflow: MlflowCfg


def load_config(path: Path | None = None) -> DetectionConfig:
    return DetectionConfig.model_validate(yaml.safe_load((path or DEFAULT_PATH).read_text()))
