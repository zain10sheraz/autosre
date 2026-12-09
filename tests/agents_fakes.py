"""Test doubles for the agents: a scripted LLM, fake Prometheus/Loki, and a ready-made deps."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agents.config import load_config
from agents.memory.store import PastIncidents
from agents.nodes.nodes import AgentDeps
from agents.tools.backends import ConfigFile, DeployLog, GitRepo
from agents.tools.builtin import NullMemory, ToolContext, build_registry
from agents.tracing import NoopTracer
from gateway import LLMResult
from ml.dataset.sources import LogLine, Series

AS_OF = 1_800_000_000.0
NARRATIVE = json.dumps(
    {
        "summary": "A bad change broke the service.",
        "impact": "Orders failed with 5xx.",
        "went_well": ["Diagnosed from deploy history"],
        "went_poorly": ["Detected only after errors started"],
        "action_items": ["Add a test for the edge case"],
    }
)


class ScriptedLLM:
    """Replays canned replies in order; records every call so tests can inspect prompts."""

    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.writer_reply = NARRATIVE
        self.calls: list[dict[str, Any]] = []

    def complete(
        self, task: str, messages: list[dict[str, Any]], *, use_cache: bool = True, **kw: Any
    ) -> LLMResult:
        self.calls.append({"task": task, "messages": messages, **kw})
        if task == "writer":  # the postmortem narrative never consumes the scripted replies
            reply = self.writer_reply
        else:
            reply = self.replies.pop(0) if self.replies else '{"action": "tool", "tool": "nope"}'
        return LLMResult(
            task=task,
            model="fake/model",
            content=reply,
            cached=False,
            latency_ms=5,
            prompt_tokens=10,
            completion_tokens=4,
            cost_usd=0.001,
        )


class FakeProm:
    def __init__(self, series: list[Series] | None = None) -> None:
        self.series = series or []
        self.queries: list[str] = []

    def query_range(self, expr: str, start: float, end: float, step: int) -> list[Series]:
        self.queries.append(expr)
        return self.series


class FakeLoki:
    def __init__(self, lines: list[LogLine] | None = None) -> None:
        self.lines = lines or []
        self.queries: list[str] = []

    def query_range(
        self, query: str, start_s: float, end_s: float, limit: int = 5000
    ) -> list[LogLine]:
        self.queries.append(query)
        return self.lines


def deploy_line(minutes_ago: float, service: str, kind: str, ref: str, summary: str) -> str:
    from datetime import UTC, datetime

    ts = datetime.fromtimestamp(AS_OF - minutes_ago * 60, UTC).isoformat()
    return json.dumps({"ts": ts, "service": service, "kind": kind, "ref": ref, "summary": summary})


def make_context(
    tmp_path: Path,
    prom: FakeProm | None = None,
    loki: FakeLoki | None = None,
    deploys: list[str] | None = None,
    env: str = "",
    repo_path: Path | None = None,
    memory: PastIncidents | None = None,
) -> ToolContext:
    cfg = load_config()
    log = tmp_path / "deploys.jsonl"
    log.write_text("\n".join(deploys or []) + "\n")
    conf = tmp_path / "chaos.env"
    conf.write_text(env)
    return ToolContext(
        prom=prom or FakeProm(),
        loki=loki or FakeLoki(),
        deploys=DeployLog(log),
        repo=GitRepo(repo_path or tmp_path),
        config_file=ConfigFile(conf),
        ranker=None,
        memory=memory or NullMemory(),
        as_of=AS_OF,
        cfg=cfg.tools,
    )


def make_deps(
    llm: ScriptedLLM,
    ctx: ToolContext,
    max_steps: int = 3,
    fix_env: Any | None = None,
    memory: PastIncidents | None = None,
) -> AgentDeps:
    cfg = load_config()
    cfg.graph.max_investigation_steps = max_steps
    return AgentDeps(
        gateway=llm,
        registry=build_registry(ctx, use_ml=False),
        cfg=cfg,
        tracer=NoopTracer(),
        fix_env=fix_env,
        memory=memory,
    )


TRIAGE = json.dumps(
    {
        "severity": "sev1",
        "suspected_services": ["payments"],
        "hypothesis": "payments config broke auth",
        "first_checks": ["recent deploys"],
    }
)


def tool_step(tool: str, **args: Any) -> str:
    return json.dumps({"thought": "check", "action": "tool", "tool": tool, "args": args})


def final_answer(
    fix_class: str, ref: str | None, evidence: str = "errors began at 12:00 [t1]"
) -> str:
    return json.dumps(
        {
            "thought": "done",
            "action": "final",
            "diagnosis": {
                "root_cause_service": "payments",
                "summary": "payments is failing",
                "mechanism": "a rotated credential no longer matches the database",
                "evidence": [evidence],
                "fix_class": fix_class,
                "confidence": 0.9,
                "suspected_change_ref": ref,
            },
        }
    )


# No change is blamed, so no change has to be read first.
FINAL = final_answer("restart", None)
# Blames a config change: the Investigator must have read it (get_service_config) first.
FINAL_CHANGE = final_answer(
    "config_change", "config-abc", "config changed 2 min before errors [t2]"
)
