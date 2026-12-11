"""Run the agents on every scenario under each ablation condition; save one JSON per run.

    uv run python -m bench run --conditions hybrid llm_only [--limit 5] [--repeats 2]

Runs are resumable: a finished run (no error) is never repeated. LLM replies are cached by the
gateway, so re-running an identical run costs nothing. Nothing here ever pushes to GitHub.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agents.fix.env import FixEnv
from agents.fix.sandbox import Sandbox
from agents.memory.embed import HashingEmbedder
from agents.memory.store import Hit, IncidentRecord, InMemoryStore, PastIncidents
from agents.state import Alert, IncidentState
from agents.wiring import Runtime, build_runtime
from bench.replay import ReplayConfig, ReplayLoki, ReplayProm
from bench.scenario import ROOT, Scenario
from ml.dataset.config import load_config as load_dataset_config

log = logging.getLogger("autosre.bench")
RESULTS = ROOT / "bench" / "results"
RUNS = RESULTS / "runs"
WORK = ROOT / "bench" / "work"
ORDER_SEED = 11


@dataclass(frozen=True)
class Condition:
    name: str
    use_ml: bool
    memory: bool
    description: str


CONDITIONS: dict[str, Condition] = {
    c.name: c
    for c in [
        Condition("llm_only", False, False, "LLM agents with the tools but no ML (no ranker)"),
        Condition("hybrid", True, False, "ML ranker hint + ranker tool + LLM agents"),
        Condition("hybrid_memory", True, True, "hybrid plus incident memory built during the run"),
    ]
}


class ScopedMemory(PastIncidents):
    """Memory that never returns an incident from the episode currently being replayed."""

    exclude_episode: str | None = None

    def hits(self, query: str, top_k: int) -> list[Hit]:
        found = super().hits(query, top_k + 12)
        skip = f"{self.exclude_episode}@" if self.exclude_episode else None
        return [h for h in found if not (skip and h.record.incident_id.startswith(skip))][:top_k]


class RepeatGateway:
    """Adds a cache-salt (`metadata`, which no provider receives) so repeat k is a fresh sample
    that is itself cached and reproducible. Repeat 0 keeps the plain cache key."""

    def __init__(self, inner: Any, repeat: int) -> None:
        self.inner, self.repeat = inner, repeat

    def complete(self, task: str, messages: list[dict[str, Any]], **kw: Any) -> Any:
        if self.repeat:
            kw["metadata"] = {"bench_repeat": self.repeat}
        return self.inner.complete(task, messages, **kw)


PROVIDER_DOWN = ("no model available", "All models failed")


def infra_failure(run: dict[str, Any]) -> str | None:
    """Why a run says nothing about the agents: the LLM providers refused (quota / rate limit).

    The graph catches such errors and still returns a state, so the exception path alone would
    count a provider outage as an agent failure.
    """
    if run.get("error"):
        return str(run["error"])
    err = (run.get("state") or {}).get("error") or ""
    if any(marker in err for marker in PROVIDER_DOWN):
        return "LLM providers unavailable: " + err[:120].replace("\n", " ")
    return None


def ordered(scenarios: list[Scenario]) -> list[Scenario]:
    """A fixed pseudo-random order, the same for every condition (matters for memory)."""
    return sorted(
        scenarios, key=lambda s: hashlib.sha256(f"{ORDER_SEED}:{s.id}".encode()).hexdigest()
    )


def run_path(condition: str, scenario_id: str, repeat: int) -> Path:
    name = scenario_id.replace("@", "_at_") + (f".r{repeat}" if repeat else "")
    return RUNS / condition / f"{name}.json"


def git(*args: str, cwd: Path) -> str:
    out = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return out.stdout.strip()


def production_checkout(rt: Runtime, s: Scenario) -> Path:
    """A clone of ShopLite at the commit that was deployed when the alert fired."""
    source = rt.ctx.repo.path
    rev = s.repo_rev or git("rev-list", "-1", f"--before={int(s.as_of)}", "HEAD", cwd=source)
    dest = WORK / "prod" / s.id.replace("@", "_at_")
    shutil.rmtree(dest, ignore_errors=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    git("clone", "-q", str(source), str(dest), cwd=ROOT)
    git("checkout", "-q", "-B", "deployed", rev, cwd=dest)
    return dest


def prepare(rt: Runtime, s: Scenario, *, fix: bool) -> None:
    """Point the real tool context at the recorded episode (nothing after `as_of` is visible)."""
    ctx = rt.ctx
    ctx.prom = ReplayProm(s.episode_dir, load_dataset_config(), cap=s.as_of)
    ctx.loki = ReplayLoki(s.episode_dir, cap=s.as_of)
    ctx.config_file = ReplayConfig(s.config_env)  # type: ignore[assignment]
    if fix and rt.deps.fix_env is not None:
        prod = production_checkout(rt, s)
        rt.deps.fix_env = FixEnv(
            source=prod,
            workspace_root=WORK / "fix" / s.id.replace("@", "_at_"),
            sandbox=Sandbox(rt.deps.cfg.fix.sandbox),
            publisher=None,  # the benchmark never touches GitHub
        )


def alert_for(s: Scenario) -> Alert:
    return Alert(
        id=s.id,
        title=s.alert_title,
        description=s.alert_description,
        fired_at=s.as_of,
        as_of=s.as_of,
    )


def run_one(rt: Runtime, s: Scenario, cond: Condition, repeat: int, *, fix: bool) -> dict[str, Any]:
    prepare(rt, s, fix=fix)
    if isinstance(rt.deps.memory, ScopedMemory):
        rt.deps.memory.exclude_episode = s.episode
    started = time.time()
    state: IncidentState | None = None
    error: str | None = None
    try:
        state = rt.investigate(alert_for(s))
    except Exception as exc:  # an infrastructure failure (rate limits, network), not an answer
        error = f"{type(exc).__name__}: {str(exc)[:300]}"
        log.warning("%s %s failed: %s", cond.name, s.id, error)
    result = {
        "scenario": s.id,
        "condition": cond.name,
        "repeat": repeat,
        "wall_s": round(time.time() - started, 1),
        "error": error,
        "state": json.loads(state.model_dump_json()) if state else None,
    }
    result["error"] = infra_failure(result)
    return result


def build(cond: Condition, repeat: int, *, fix: bool) -> Runtime:
    rt = build_runtime(use_ml=cond.use_ml, with_fixer=fix, use_memory=False)
    rt.deps.gateway = RepeatGateway(rt.deps.gateway, repeat)
    if cond.memory:
        memory = ScopedMemory(InMemoryStore(HashingEmbedder(rt.deps.cfg.memory.embedding_dim)), 0.4)
        memory.min_similarity = rt.deps.cfg.memory.min_similarity
        rt.deps.cfg.memory.enabled = True
        rt.deps.memory = memory
        rt.ctx.memory = memory
    return rt


def run_all(
    scenarios: list[Scenario],
    conditions: list[str],
    *,
    repeats: int = 1,
    fix: bool = True,
    limit: int | None = None,
) -> None:
    for repeat in range(repeats):
        for name in conditions:
            cond = CONDITIONS[name]
            rt = build(cond, repeat, fix=fix)  # fresh memory per (condition, repeat)
            todo = ordered(scenarios)[:limit]
            for i, s in enumerate(todo, 1):
                path = run_path(name, s.id, repeat)
                if path.exists() and not infra_failure(json.loads(path.read_text())):
                    # a finished run still has to teach the memory condition what it learned
                    replay_memory(rt, path)
                    continue
                log.info("[%s r%d %d/%d] %s", name, repeat, i, len(todo), s.id)
                result = run_one(rt, s, cond, repeat, fix=fix)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(result))
                shutil.rmtree(WORK / "fix" / s.id.replace("@", "_at_"), ignore_errors=True)
                shutil.rmtree(WORK / "prod" / s.id.replace("@", "_at_"), ignore_errors=True)


def replay_memory(rt: Runtime, path: Path) -> None:
    """Re-teach memory from a saved run so that resuming gives the same memory as running."""
    if not isinstance(rt.deps.memory, ScopedMemory):
        return
    data = json.loads(path.read_text())
    st = data.get("state")
    if st and st.get("remembered") and st.get("diagnosis") and st.get("fix"):
        state = IncidentState.model_validate(st)
        d, f = state.diagnosis, state.fix
        assert d is not None and f is not None
        rt.deps.memory.remember(
            IncidentRecord(
                incident_id=state.alert.id,
                service=d.root_cause_service,
                fix_class=d.fix_class,
                symptoms=f"{state.alert.title}. {state.alert.description}".strip(),
                root_cause=d.summary,
                mechanism=d.mechanism,
                resolution=f.plan.description,
            )
        )
