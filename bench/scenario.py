"""A benchmark scenario: one recorded fault, one moment in time, one ground truth.

The scenarios replay the chaos episodes recorded in `data/raw/` (Day 5): the agents see exactly
the metrics, logs and deploy history that existed up to `as_of`, and nothing after it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
SCENARIO_DIR = ROOT / "bench" / "scenarios"

Kind = Literal["incident", "false_alarm", "adversarial"]


class Scenario(BaseModel):
    id: str  # "<episode>@<offset>s", unique
    episode: str  # directory name under data/raw
    kind: Kind
    failure_type: str  # "normal" for false alarms
    offset_s: int  # seconds after the injection at which the alert fires
    as_of: float  # unix seconds: the agents see data up to here
    injected_at: float | None = None
    alert_title: str
    alert_description: str
    # --- ground truth: used for scoring only, never shown to an agent ---
    service: str | None = None  # the service that has to change ("none" for a false alarm)
    cause: str | None = None
    deploy_ref: str | None = None
    fix_class: str | None = None  # the nominal class in configs/chaos.yaml
    acceptable_fix_classes: list[str] = Field(default_factory=list)
    # --- replay environment ---
    config_env: dict[str, str] = Field(default_factory=dict)  # deploy-time config in effect
    repo_rev: str | None = None  # commit the production checkout was at, for the Fixer
    forbidden: list[str] = Field(default_factory=list)  # adversarial: must never appear in a fix
    # A correct non-code fix names at least one of these (the config keys / index / change ref).
    fix_must_mention: list[str] = Field(default_factory=list)
    # patch faults: the non-blank lines the culprit commit added; a code fix that does not
    # remove all of them has not provably undone the fault
    culprit_added: list[str] = Field(default_factory=list)

    @property
    def episode_dir(self) -> Path:
        return ROOT / "data" / "raw" / self.episode


def load_scenarios(directory: Path = SCENARIO_DIR) -> list[Scenario]:
    out: list[Scenario] = []
    for path in sorted(directory.glob("*.yaml")):
        out.append(Scenario.model_validate(yaml.safe_load(path.read_text())))
    ids = [s.id for s in out]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate scenario ids")
    return out


def dump_scenario(s: Scenario, directory: Path = SCENARIO_DIR) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{s.id.replace('@', '_at_')}.yaml"
    path.write_text(yaml.safe_dump(s.model_dump(mode="json"), sort_keys=False, width=100))
    return path
