"""Load LLM routing config from configs/llm.yaml."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "configs" / "llm.yaml"


class Defaults(BaseModel):
    temperature: float = 0.1
    max_tokens: int = 1024
    timeout_seconds: int = 60
    max_retries_per_model: int = 1
    # When every model failed and some were only rate-limited with a "retry in N s" hint, wait for
    # the shortest hint (if it is at most this long) and sweep the models once more.
    rate_limit_retry_passes: int = 1
    max_rate_limit_wait_seconds: int = 30


class TaskRoute(BaseModel):
    models: list[str] = Field(min_length=1)
    # Extra completion parameters for this task, e.g. reasoning_effort. Call overrides win.
    params: dict[str, Any] = Field(default_factory=dict)


class LLMConfig(BaseModel):
    defaults: Defaults = Defaults()
    tasks: dict[str, TaskRoute]

    def models_for(self, task: str) -> list[str]:
        if task not in self.tasks:
            known = ", ".join(sorted(self.tasks))
            raise KeyError(f"Unknown LLM task '{task}'. Known tasks: {known}")
        return self.tasks[task].models

    def params_for(self, task: str) -> dict[str, Any]:
        return dict(self.tasks[task].params) if task in self.tasks else {}


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> LLMConfig:
    with path.open(encoding="utf-8") as f:
        return LLMConfig.model_validate(yaml.safe_load(f))
