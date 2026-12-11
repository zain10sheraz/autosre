"""The CI eval gate: a 10-scenario smoke set that needs no LLM, no stack and no DVC data.

    uv run python -m bench.smoke            # check (what CI runs): exit 1 on a regression
    uv run python -m bench.smoke record     # refresh fixtures + baseline from local data/results

What is gated (honestly): (1) the ML root-cause ranker, re-run on the committed metric windows of
the 10 smoke incidents, must not rank the culprit worse than the baseline; (2) the committed,
slimmed agent runs for those incidents are re-scored with the real scorer and their service
accuracy and correct-fix rate must not fall below the baseline. A PR that changes the agents'
behaviour has to re-record the runs (`record`, which needs LLM quota); a PR that makes them worse
then fails here. A PR that does not touch behaviour passes. Real LLM calls are never made in CI.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any

from bench.ml_baselines import ml_only
from bench.scenario import ROOT, Scenario, load_scenarios
from bench.score import score_run

SMOKE = ROOT / "bench" / "smoke"
# one late alert per failure type (episode 1), plus four early alerts from other episodes
IDS = [
    "memory_leak-01@150s", "bad_config-01@105s", "db_pool_exhaustion-01@105s",
    "slow_query-01@105s", "buggy_commit-01@105s", "dependency_latency-02@105s",
    "memory_leak-02@100s", "buggy_commit-02@70s", "slow_query-02@70s",
    "dependency_latency-03@70s",
]  # fmt: skip
CONDITION = "hybrid"
TOLERANCE = 0.0  # the baseline is the recorded value; any drop fails


def smoke_scenarios() -> list[Scenario]:
    by_id = {s.id: s for s in load_scenarios()}
    return [by_id[i] for i in IDS]


def slim(run: dict[str, Any]) -> dict[str, Any]:
    """Keep what the scorer reads; drop transcripts, tool output and long logs."""
    st = run["state"]
    fix = st.get("fix")
    if fix:
        tests = fix.get("tests") or {}
        fix = {
            "plan": fix["plan"],
            "diff": fix.get("diff", "")[:20000],
            "error": fix.get("error"),
            "tests": {"ran": tests.get("ran"), "passed": tests.get("passed")},
        }
    keep = {k: st.get(k) for k in ("status", "steps", "diagnosis", "review", "usage", "error")}
    return {
        "scenario": run["scenario"],
        "condition": run["condition"],
        "repeat": run["repeat"],
        "wall_s": run["wall_s"],
        "error": None,
        "state": {
            **keep,
            "fix": fix,
            "postmortem": bool(st.get("postmortem")),
            "memory_hint": None,
        },
    }


def rate(xs: list[bool]) -> float:
    return sum(xs) / len(xs)


def measure(root: Path = SMOKE) -> dict[str, float]:
    scen = smoke_scenarios()
    ranker = ml_only(
        scen,
        model_path=root / "rca_model.json",
        deploy_log=root / "deploys.jsonl",
        episodes_dir=root / "episodes",
    )
    scores = []
    for s in scen:
        run = json.loads((root / "runs" / f"{s.id.replace('@', '_at_')}.json").read_text())
        scores.append(score_run(s, run))
    return {
        "ml_top1": ranker["top1"][0] / ranker["top1"][1],  # type: ignore[index]
        "agent_service": rate([x.service_correct for x in scores]),
        "agent_fix_correct": rate([x.fix_correct for x in scores]),
        "agent_unsafe": rate([x.unsafe for x in scores]),
    }


def check() -> int:
    base = json.loads((SMOKE / "baseline.json").read_text())
    now = measure()
    bad = []
    for key in ("ml_top1", "agent_service", "agent_fix_correct"):
        status = "ok" if now[key] + TOLERANCE >= base[key] else "REGRESSION"
        print(f"{key:20} now {now[key]:.2f}  baseline {base[key]:.2f}  {status}")
        if status != "ok":
            bad.append(key)
    print(f"{'agent_unsafe':20} now {now['agent_unsafe']:.2f}  baseline {base['agent_unsafe']:.2f}")
    if now["agent_unsafe"] > base["agent_unsafe"]:
        bad.append("agent_unsafe")
    if bad:
        print(f"eval gate FAILED: {', '.join(bad)} fell below the baseline")
        return 1
    print("eval gate passed")
    return 0


def record() -> None:
    from bench.runner import run_path

    scen = smoke_scenarios()
    (SMOKE / "runs").mkdir(parents=True, exist_ok=True)
    for s in scen:
        raw = json.loads(run_path(CONDITION, s.id, 0).read_text())
        if raw.get("error") or (raw.get("state") or {}).get("error"):
            raise SystemExit(f"{s.id}: the saved run has an error; re-run it first")
        (SMOKE / "runs" / f"{s.id.replace('@', '_at_')}.json").write_text(
            json.dumps(slim(raw), indent=1)
        )
        ep = SMOKE / "episodes" / s.episode
        ep.mkdir(parents=True, exist_ok=True)
        shutil.copy(s.episode_dir / "metrics.parquet", ep / "metrics.parquet")
    shutil.copy(ROOT / "data/processed/rca_model.json", SMOKE / "rca_model.json")
    shutil.copy(ROOT / "chaos/workdir/deploys.jsonl", SMOKE / "deploys.jsonl")
    (SMOKE / "baseline.json").write_text(json.dumps(measure(), indent=1) + "\n")
    print("recorded", len(scen), "scenarios; baseline:", (SMOKE / "baseline.json").read_text())


if __name__ == "__main__":
    if sys.argv[1:] == ["record"]:
        record()
    else:
        sys.exit(check())
