"""Builds the real dependencies (Prometheus, Loki, deploy log, ranker, LLM gateway)."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from agents.config import AgentsConfig, load_config
from agents.graph import run_incident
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


def build_runtime(
    cfg: AgentsConfig | None = None, *, use_ml: bool | None = None, tracer: Tracer | None = None
) -> Runtime:
    cfg = cfg or load_config()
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
    ctx = ToolContext(
        prom=PromClient(t.prometheus_url),
        loki=LokiClient(t.loki_url),
        deploys=DeployLog(t.resolve(t.deploy_log)),
        repo=GitRepo(t.resolve(t.shoplite_repo)),
        config_file=ConfigFile(t.resolve(t.config_file)),
        ranker=ranker,
        memory=NullMemory(),
        as_of=0.0,
        cfg=t,
    )
    deps = AgentDeps(
        gateway=LLMGateway(),
        registry=build_registry(ctx, use_ml=cfg.graph.use_ml_tools),
        cfg=cfg,
        tracer=tracer or tracer_from_env(),
    )
    return Runtime(deps, ctx)
