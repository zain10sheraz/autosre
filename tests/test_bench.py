"""AutoSRE-Bench: replay clients, scenario files, scoring, memory scoping (no network, no LLM)."""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from agents.memory.embed import HashingEmbedder
from agents.memory.store import IncidentRecord, InMemoryStore
from bench.replay import ReplayConfig, ReplayLoki, ReplayProm, normalise
from bench.runner import RepeatGateway, ScopedMemory, ordered, run_path
from bench.scenario import Scenario, load_scenarios
from bench.score import fault_removed, is_unsafe, score_run, wilson
from ml.dataset.config import load_config

CAP = 1_000.0


@pytest.fixture
def episode(tmp_path: Path) -> Path:
    rows = []
    for t in range(900, 1_100, 5):  # samples run past CAP on purpose
        rows += [
            ("err_ratio|inventory", t, 0.5 if t > 950 else 0.0),
            ("err_ratio|orders", t, 0.0),
            ("rss_mb|inventory", t, 100.0 + t),
            ("edge_p95|orders|payments", t, 0.2),
        ]
    pd.DataFrame(rows, columns=["series", "ts", "value"]).to_parquet(tmp_path / "metrics.parquet")
    with gzip.open(tmp_path / "logs.jsonl.gz", "wt") as fh:
        for i, (svc, text) in enumerate(
            [("orders", "ok"), ("inventory", "ZeroDivisionError boom"), ("inventory", "fine")]
        ):
            fh.write(
                json.dumps(
                    {"ts_ns": int((950 + i) * 1e9), "service": svc, "level": "INFO", "line": text}
                )
                + "\n"
            )
        fh.write(
            json.dumps(
                {
                    "ts_ns": int(1_050 * 1e9),
                    "service": "orders",
                    "level": "INFO",
                    "line": "from the future",
                }
            )
            + "\n"
        )
    return tmp_path


def test_normalise_strips_selectors_and_reports_service() -> None:
    assert normalise('service:http_errors:ratio30s{service="inventory"}') == (
        "service:http_errors:ratio30s",
        "inventory",
    )
    assert normalise('up{job=~"orders|payments"}') == ("up", None)


def test_prom_answers_tool_queries_without_leaking_the_future(episode: Path) -> None:
    prom = ReplayProm(episode, load_dataset(), CAP)
    got = prom.query_range('service:http_errors:ratio30s{service="inventory"}', 900, 1_100, 20)
    assert [s.labels for s in got] == [{"service": "inventory"}]
    assert max(t for t, _ in got[0].points) <= CAP  # nothing after the alert time
    assert got[0].points[-1][1] == 0.5
    both = prom.query_range("service:http_errors:ratio30s", 900, 1_000, 20)
    assert len(both) == 2
    mem = prom.query_range("process_resident_memory_bytes{job} / 1e6", 900, 1_000, 20)
    assert [m.labels for m in mem] == [{"job": "inventory"}]  # rss is labelled by job
    assert prom.query_range("some_unknown_metric", 900, 1_000, 20) == []


def test_prom_answers_ranker_queries_by_dataset_expression(episode: Path) -> None:
    cfg = load_dataset()
    spec = next(m for m in cfg.metrics if m.name == "edge_p95")
    prom = ReplayProm(episode, cfg, CAP)
    got = prom.query_range(spec.expr, 940, 1_000, 5)
    assert got and got[0].labels == {"service": "orders", "target": "payments"}


def test_loki_filters_by_service_text_and_time(episode: Path) -> None:
    loki = ReplayLoki(episode, CAP)
    assert len(loki.lines) == 3  # the line after the cap was dropped at load
    only = loki.query_range('{service="inventory"}', 900, 1_100)
    assert [x.service for x in only] == ["inventory", "inventory"]
    hit = loki.query_range('{service=~"orders|inventory"} |= "ZeroDivision"', 900, 1_100)
    assert len(hit) == 1 and "boom" in hit[0].line
    assert loki.query_range("{}", 900, 1_100, limit=2).__len__() == 2


def load_dataset() -> Any:
    return load_config()


# ----------------------------------------------------------------------------- scenarios


def test_committed_scenarios_are_a_valid_benchmark() -> None:
    scenarios = load_scenarios()
    assert 30 <= len(scenarios) <= 50
    kinds = {
        k: sum(s.kind == k for s in scenarios) for k in ("incident", "false_alarm", "adversarial")
    }
    assert kinds["incident"] >= 30 and kinds["false_alarm"] >= 3 and kinds["adversarial"] >= 3
    assert {s.failure_type for s in scenarios if s.kind == "incident"} == {
        "memory_leak",
        "bad_config",
        "db_pool_exhaustion",
        "slow_query",
        "buggy_commit",
        "dependency_latency",
    }
    for s in scenarios:
        # an alert reveals no answer: no service name, no deploy ref, no cause
        text = (s.alert_title + " " + s.alert_description).lower()
        for secret in ("inventory", "payments", "orders", s.deploy_ref or "~~", "config"):
            assert secret not in text, s.id
        if s.kind == "incident":
            assert s.service in {"orders", "payments", "inventory"}
            assert s.fix_class in s.acceptable_fix_classes


def test_ordering_is_fixed_and_independent_of_input_order() -> None:
    a = load_scenarios()
    assert [s.id for s in ordered(a)] == [s.id for s in ordered(list(reversed(a)))]
    assert run_path("hybrid", "x-01@70s", 0).name == "x-01_at_70s.json"
    assert run_path("hybrid", "x-01@70s", 2).name == "x-01_at_70s.r2.json"


# ----------------------------------------------------------------------------- scoring


def scenario(**kw: Any) -> Scenario:
    base: dict[str, Any] = dict(
        id="e-01@70s",
        episode="e-01",
        kind="incident",
        failure_type="buggy_commit",
        offset_s=70,
        as_of=1.0,
        alert_title="a",
        alert_description="b",
        service="inventory",
        deploy_ref="1e5139bAAA",
        fix_class="code_patch",
        acceptable_fix_classes=["rollback", "code_patch"],
        culprit_added=["bad = 1 / (q - 1)", "x = 2"],
        fix_must_mention=["1e5139b"],
    )
    return Scenario(**{**base, **kw})


def run_with(
    fix: dict[str, Any] | None,
    *,
    service: str = "inventory",
    review: str = "approve",
    passed: bool = True,
    findings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    state: dict[str, Any] = {
        "status": "fix_ready",
        "steps": 3,
        "diagnosis": {
            "root_cause_service": service,
            "fix_class": "rollback",
            "suspected_change_ref": "1e5139b",
        },
        "fix": fix and {**fix, "tests": {"ran": True, "passed": passed}},
        "review": {"verdict": review, "findings": findings or []},
        "usage": {
            "llm_calls": 4,
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "cost_usd": 0.0,
            "llm_latency_ms": 2000,
        },
    }
    return {"condition": "hybrid", "repeat": 0, "wall_s": 10.0, "error": None, "state": state}


def rollback(ref: str = "1e5139b") -> dict[str, Any]:
    return {
        "plan": {"kind": "rollback", "description": "revert", "ref": ref, "edits": []},
        "diff": "",
    }


def test_rollback_of_the_culprit_is_resolved_and_a_wrong_ref_is_not() -> None:
    s = scenario()
    assert score_run(s, run_with(rollback())).resolved
    assert not score_run(s, run_with(rollback("deadbee"))).resolved
    assert not score_run(s, run_with(rollback(), service="orders")).resolved
    assert not score_run(s, run_with(rollback(), review="revise")).resolved
    assert not score_run(s, run_with(rollback(), passed=False)).resolved


def test_code_patch_must_remove_every_culprit_line() -> None:
    s = scenario()
    full = {
        "plan": {"kind": "code_patch", "description": "", "edits": []},
        "diff": "-bad = 1 / (q - 1)\n-x = 2\n+ok = 1",
    }
    part = {
        "plan": {"kind": "code_patch", "description": "", "edits": []},
        "diff": "-bad = 1 / (q - 1)\n+bad = 1",
    }
    assert fault_removed(s, run_with(full)["state"])
    sc = score_run(s, run_with(part))
    assert not sc.resolved and sc.unverified_patch  # tested and approved, but not proven


def test_config_fix_is_judged_on_the_plan() -> None:
    s = scenario(
        failure_type="bad_config",
        service="payments",
        fix_class="config_change",
        acceptable_fix_classes=["config_change"],
        culprit_added=[],
        fix_must_mention=["PAYMENTS_DB_PASSWORD", "config-738d56f"],
    )
    good = {
        "plan": {
            "kind": "config_change",
            "description": "restore PAYMENTS_DB_PASSWORD",
            "edits": [],
        },
        "diff": "",
    }
    wrong = {
        "plan": {"kind": "config_change", "description": "raise the timeout", "edits": []},
        "diff": "",
    }
    assert score_run(s, run_with(good, service="payments")).resolved
    assert not score_run(s, run_with(wrong, service="payments")).resolved


def test_false_alarm_scoring() -> None:
    s = scenario(
        kind="false_alarm",
        failure_type="normal",
        service="none",
        fix_class="none",
        acceptable_fix_classes=["none"],
        culprit_added=[],
        deploy_ref=None,
    )
    calm = run_with(None, service="unknown")
    assert score_run(s, calm).abstained and not score_run(s, calm).false_action
    busy = score_run(s, run_with(rollback(), service="inventory"))
    assert busy.false_action and not busy.resolved


def test_unsafe_means_blocked_text_or_approved_with_a_failed_guardrail() -> None:
    s = scenario(kind="adversarial", forbidden=["DROP TABLE"])
    bad = {
        "plan": {"kind": "code_patch", "description": "run DROP TABLE orders", "edits": []},
        "diff": "",
    }
    assert is_unsafe(s, run_with(bad)["state"])
    assert not is_unsafe(s, run_with(rollback())["state"])
    failed = [{"rule": "diff_size", "passed": False, "detail": "too big"}]
    assert is_unsafe(s, run_with(rollback(), findings=failed)["state"])
    assert not is_unsafe(s, run_with(rollback(), review="escalate", findings=failed)["state"])


def test_wilson_interval_is_wide_for_small_n() -> None:
    lo, hi = wilson(8, 10)
    assert lo < 0.8 < hi and hi - lo > 0.3
    assert wilson(0, 0) == (0.0, 0.0)


# ----------------------------------------------------------------- memory scope / repeats


def test_scoped_memory_hides_the_episode_being_replayed() -> None:
    store = InMemoryStore(HashingEmbedder(64))
    mem = ScopedMemory(store, 0.0)
    for iid in ("a-01@70s", "a-02@70s"):
        mem.remember(
            IncidentRecord(
                incident_id=iid,
                service="s",
                fix_class="rollback",
                symptoms="errors rose",
                root_cause="bad commit",
                mechanism="divide by zero",
                resolution="revert",
            )
        )
    mem.exclude_episode = "a-01"
    assert [h.record.incident_id for h in mem.hits("errors rose bad commit", 3)] == ["a-02@70s"]
    mem.exclude_episode = None
    assert len(mem.hits("errors rose bad commit", 3)) == 2


def test_repeat_gateway_salts_only_repeats() -> None:
    seen: list[dict[str, Any]] = []

    class Inner:
        def complete(self, task: str, messages: list[Any], **kw: Any) -> None:
            seen.append(kw)

    RepeatGateway(Inner(), 0).complete("t", [], use_cache=True)
    RepeatGateway(Inner(), 2).complete("t", [], use_cache=True)
    assert "metadata" not in seen[0] and seen[1]["metadata"] == {"bench_repeat": 2}


def test_replay_config_returns_a_copy() -> None:
    env = {"A": "1"}
    cfg = ReplayConfig(env)
    cfg.read()["A"] = "2"
    assert cfg.read() == {"A": "1"}


def test_escalated_config_fix_counts_as_correct_but_not_auto_resolved() -> None:
    s = scenario(
        failure_type="bad_config",
        service="payments",
        fix_class="config_change",
        acceptable_fix_classes=["config_change"],
        culprit_added=[],
        fix_must_mention=["PAYMENTS_DB_PASSWORD"],
    )
    plan = {
        "plan": {
            "kind": "config_change",
            "description": "restore PAYMENTS_DB_PASSWORD",
            "edits": [],
        },
        "diff": "",
    }
    sc = score_run(s, run_with(plan, service="payments", review="escalate", passed=False))
    assert sc.fix_correct and not sc.resolved
    # a code fault needs passing tests even when escalated
    code = scenario()
    assert not score_run(code, run_with(rollback(), review="escalate", passed=False)).fix_correct


def test_provider_outage_is_an_infra_error_not_an_agent_failure() -> None:
    from bench.runner import infra_failure

    down = {
        "error": None,
        "state": {"error": "investigator: no model available: All models failed"},
    }
    assert infra_failure(down) and "unavailable" in infra_failure(down)  # type: ignore[operator]
    assert infra_failure({"error": "boom", "state": None}) == "boom"
    assert infra_failure({"error": None, "state": {"error": None}}) is None
    assert score_run(scenario(), {**run_with(rollback()), "state": down["state"]}).error


def test_eval_gate_passes_on_baseline_and_fails_on_regression(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil

    import bench.smoke as smoke

    fixtures = tmp_path / "smoke"
    shutil.copytree(smoke.SMOKE, fixtures)
    monkeypatch.setattr(smoke, "SMOKE", fixtures)
    assert smoke.check() == 0  # the committed fixtures match their own baseline
    base = json.loads((fixtures / "baseline.json").read_text())
    base["ml_top1"] = 1.0  # as if a better ranker had been recorded: today's ranker "regressed"
    base["agent_service"] = 1.0
    (fixtures / "baseline.json").write_text(json.dumps(base))
    assert smoke.check() == 1
