"""Load LLM routing config from configs/llm.yaml."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, Field

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "configs" / "llm.yaml"


class Defaults(BaseModel):
    temperature: float = 0.1
    max_tokens: int = 1024
    timeout_seconds: int = 60
    max_retries_per_model: int = 1


class TaskRoute(BaseModel):
    models: list[str] = Field(min_length=1)


class LLMConfig(BaseModel):
    defaults: Defaults = Defaults()
    tasks: dict[str, TaskRoute]

    def models_for(self, task: str) -> list[str]:
        if task not in self.tasks:
            known = ", ".join(sorted(self.tasks))
            raise KeyError(f"Unknown LLM task '{task}'. Known tasks: {known}")
        return self.tasks[task].models


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> LLMConfig:
    with path.open(encoding="utf-8") as f:
        return LLMConfig.model_validate(yaml.safe_load(f))
