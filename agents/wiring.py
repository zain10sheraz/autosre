"""Builds the real dependencies (Prometheus, Loki, deploy log, ranker, LLM gateway)."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

from agents.config import AgentsConfig, load_config
from agents.fix.env import FixEnv
from agents.fix.publish import Publisher
from agents.fix.sandbox import Sandbox
from agents.graph import run_incident
from agents.memory.embed import HashingEmbedder
from agents.memory.store import InMemoryStore, PastIncidents, PgVectorStore
from agents.nodes.nodes import AgentDeps
from agents.state import Alert, IncidentState
from agents.tools.backends import ConfigFile, DeployLog, GitRepo, RankBackend
from agents.tools.builtin import NullMemory, ToolContext, build_registry
from agents.tracing import Tracer, tracer_from_env
from gateway import LLMGateway
from ml.dataset.config import load_config as load_dataset_config
from ml.dataset.sources import LokiClient, PromClient
from ml.rca.config import load_config as load_rca_config

log = logging.getLogger("autosre.agents")


@dataclass
class Runtime:
    deps: AgentDeps
    ctx: ToolContext

    def investigate(self, alert: Alert) -> IncidentState:
        self.ctx.as_of = alert.as_of  # every tool window ends at the incident time
        return run_incident(alert, self.deps)


def build_fix_env(cfg: AgentsConfig) -> FixEnv:
    """The Fixer's world. The publisher is None unless GITHUB_TOKEN and GITHUB_FIX_REPO are set;
    it raises if GITHUB_FIX_REPO is not an allowed repository (so a typo cannot target autosre)."""
    f = cfg.fix
    return FixEnv(
        source=cfg.tools.resolve(cfg.tools.shoplite_repo),
        workspace_root=cfg.tools.resolve(f.workspace_root),
        sandbox=Sandbox(f.sandbox),
        publisher=Publisher.from_env(
            allowed_names=f.allowed_repo_names,
            base_prefix=f.base_branch_prefix,
            fix_prefix=f.fix_branch_prefix,
        ),
    )


def build_memory(cfg: AgentsConfig) -> PastIncidents | None:
    """pgvector on the compose Postgres; an in-process store (lost at exit) if it is unreachable."""
    m = cfg.memory
    if not m.enabled:
        return None
    embedder = HashingEmbedder(m.embedding_dim)
    dsn = "postgresql://{u}:{p}@{h}:{port}/{d}".format(
        u=os.environ.get("POSTGRES_USER", "autosre"),
        p=os.environ.get("POSTGRES_PASSWORD", "autosre"),
        h=os.environ.get("POSTGRES_HOST", "localhost"),
        port=os.environ.get("POSTGRES_PORT", "5432"),
        d=os.environ.get("POSTGRES_DB", "autosre"),
    )
    try:
        return PastIncidents(PgVectorStore(dsn, embedder, m.table), m.min_similarity)
    except Exception as exc:
        log.warning(
            "pgvector unavailable (%s); incident memory is in-process only", type(exc).__name__
        )
        return PastIncidents(InMemoryStore(embedder), m.min_similarity)


def build_runtime(
    cfg: AgentsConfig | None = None,
    *,
    use_ml: bool | None = None,
    tracer: Tracer | None = None,
    with_fixer: bool = True,
    use_memory: bool | None = None,
) -> Runtime:
    cfg = cfg or load_config()
    if use_memory is not None:
        cfg.memory.enabled = use_memory
    if use_ml is not None:
        cfg.graph.use_ml_tools = use_ml
    t = cfg.tools
    ranker: RankBackend | None = None
    model_path = t.resolve(t.rca_model)
    if cfg.graph.use_ml_tools:
        if model_path.exists():
            ranker = RankBackend.load(model_path, load_rca_config(), load_dataset_config())
        else:
            log.warning("no ranker at %s (run `make rca-eval`); continuing LLM-only", model_path)
            cfg.graph.use_ml_tools = False
    memory = build_memory(cfg)
    ctx = ToolContext(
        prom=PromClient(t.prometheus_url),
        loki=LokiClient(t.loki_url),
        deploys=DeployLog(t.resolve(t.deploy_log)),
        repo=GitRepo(t.resolve(t.shoplite_repo)),
        config_file=ConfigFile(t.resolve(t.config_file)),
        ranker=ranker,
        memory=memory or NullMemory(),
        as_of=0.0,
        cfg=t,
    )
    deps = AgentDeps(
        gateway=LLMGateway(),
        registry=build_registry(ctx, use_ml=cfg.graph.use_ml_tools),
        cfg=cfg,
        tracer=tracer or tracer_from_env(),
        fix_env=build_fix_env(cfg) if with_fixer else None,
        memory=memory,
    )
    return Runtime(deps, ctx)
