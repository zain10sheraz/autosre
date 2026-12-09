"""Typed config for the agents (configs/agents.yaml)."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = REPO_ROOT / "configs" / "agents.yaml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GraphCfg(_Strict):
    max_investigation_steps: int = Field(ge=1)
    max_fix_attempts: int = Field(ge=0)
    max_llm_retries: int = Field(ge=0)
    use_ml_tools: bool = True
    # An "unknown" verdict is refused until this many probes have run (healthy systems still
    # end as unknown; it just has to be after looking).
    min_probes_before_unknown: int = Field(default=3, ge=0)


class LlmCfg(_Strict):
    triage_max_tokens: int = Field(ge=256)
    investigator_max_tokens: int = Field(ge=256)
    writer_max_tokens: int = Field(ge=256)


class GuardrailCfg(_Strict):
    auto_approved: list[str]
    require_approval: list[str]
    blocked_patterns: list[str]


class MemoryCfg(_Strict):
    enabled: bool
    table: str
    embedding_dim: int = Field(ge=16)
    top_k_past_incidents: int = Field(ge=1)
    min_similarity: float = Field(ge=-1, le=1)


class ToolsCfg(_Strict):
    prometheus_url: str
    loki_url: str
    workdir: Path
    deploy_log: Path
    shoplite_repo: Path
    config_file: Path
    rca_model: Path
    max_output_chars: int = Field(ge=200)
    redact_keys: list[str]
    services: list[str]

    def resolve(self, path: Path) -> Path:
        return path if path.is_absolute() else REPO_ROOT / path


class SandboxCfg(_Strict):
    image: str
    dockerfile: Path
    build_context: Path
    memory: str
    cpus: float = Field(gt=0)
    timeout_s: int = Field(ge=10)
    tests_path: str


class LimitsCfg(_Strict):
    max_files: int = Field(ge=1)
    max_changed_lines: int = Field(ge=1)


class FixCfg(_Strict):
    workspace_root: Path
    open_prs: bool  # false: stop at a reviewed, tested branch (status fix_ready)
    min_confidence: float = Field(ge=0, le=1)  # below this, a diagnosis is not acted on
    allowed_repo_names: list[str]  # the publisher refuses any other repository
    base_branch_prefix: str  # branch holding the deployed state the PR is made against
    fix_branch_prefix: str
    fixer_max_tokens: int = Field(ge=256)
    reviewer_max_tokens: int = Field(ge=256)
    sandbox: SandboxCfg
    limits: LimitsCfg


class AgentsConfig(_Strict):
    graph: GraphCfg
    llm: LlmCfg
    fix: FixCfg
    guardrails: GuardrailCfg
    memory: MemoryCfg
    tools: ToolsCfg


def load_config(path: Path | None = None) -> AgentsConfig:
    return AgentsConfig.model_validate(yaml.safe_load((path or DEFAULT_PATH).read_text()))
