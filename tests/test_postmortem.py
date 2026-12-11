"""Postmortem: deterministic facts, LLM narrative, graceful degradation, and the PR body."""

from __future__ import annotations

from pathlib import Path

from agents.graph import route_after_postmortem, run_incident
from agents.nodes.fix_nodes import pr_body
from agents.postmortem import Narrative, facts, render, seconds_to_diagnosis, timeline
from agents.state import (
    Alert,
    Diagnosis,
    FixPlan,
    FixResult,
    IncidentState,
    Review,
    TestRun,
    TraceEvent,
)
from tests.agents_fakes import (
    AS_OF,
    FINAL,
    TRIAGE,
    ScriptedLLM,
    make_context,
    make_deps,
    tool_step,
)

ALERT = Alert(
    id="inc-7", title="HighErrorRate", description="payments 5xx", fired_at=AS_OF, as_of=AS_OF
)
NARRATIVE = Narrative(
    summary="A rotated credential broke payments.",
    impact="Orders failed with 5xx.",
    went_well=["Found the change from the deploy log"],
    went_poorly=["No alert on credential rotation"],
    action_items=["Validate credentials before rollout"],
)


def node(name: str, offset: float, output: str = "", error: bool = False) -> TraceEvent:
    return TraceEvent(
        kind="node",
        name=name,
        started_at=AS_OF + offset,
        duration_ms=2000,
        output=output,
        error=error,
    )


def finished() -> IncidentState:
    return IncidentState(
        alert=ALERT,
        status="pr_opened",
        steps=3,
        diagnosis=Diagnosis(
            root_cause_service="payments",
            summary="payments cannot reach its database",
            mechanism="a rotated credential no longer matches",
            evidence=["errors began at 12:00 [t1]"],
            fix_class="rollback",
            confidence=0.9,
            suspected_change_ref="abc1234",
        ),
        fix=FixResult(
            plan=FixPlan(kind="rollback", service="payments", description="Revert abc1234"),
            files=["payments/app/config.py"],
            tests=TestRun(ran=True, passed=True, duration_s=4.2),
        ),
        review=Review(verdict="approve", reasons=["ok"]),
        trace=[node("investigate#2", 20, "probe"), node("triage", 0, "sev1"), node("fix#1", 40)],
    )


def test_timeline_is_in_time_order_and_starts_with_the_alert() -> None:
    lines = timeline(finished())
    assert "alert fired" in lines[0] and "HighErrorRate" in lines[0]
    assert [x.split("` ")[1].split(" ")[0] for x in lines[1:]] == [
        "triage",
        "investigate#2",
        "fix#1",
    ]


def test_time_to_diagnosis_is_alert_to_end_of_the_last_investigation_step() -> None:
    assert seconds_to_diagnosis(finished()) == 22.0  # started +20 s, took 2 s
    assert seconds_to_diagnosis(IncidentState(alert=ALERT)) is None


def test_facts_contain_only_recorded_things() -> None:
    text = facts(finished())
    assert (
        "abc1234" in text
        and "Sandbox tests: passed" in text
        and "Reviewer verdict: approve" in text
    )
    assert "payments cannot reach its database" in text


def test_rendered_postmortem_has_every_section_and_the_narrative() -> None:
    md = render(finished(), NARRATIVE)
    for heading in (
        "# Postmortem: HighErrorRate (inc-7)",
        "## Summary",
        "## Impact",
        "## Timeline (UTC)",
        "## Root cause",
        "## Resolution",
        "## What went well",
        "## What went poorly",
        "## Action items",
    ):
        assert heading in md
    assert "Validate credentials before rollout" in md and "Time to diagnosis:** 22.0s" in md


def test_without_the_writer_model_the_facts_are_still_recorded() -> None:
    md = render(finished(), None)
    assert "Writer model was unavailable" in md and "## Timeline" in md and "## Root cause" in md
    assert "## Action items" not in md  # nothing is made up in its place


def test_graph_writes_a_postmortem_even_for_an_inconclusive_run(tmp_path: Path) -> None:
    llm = ScriptedLLM(["not json"] * 12)
    state = run_incident(ALERT, make_deps(llm, make_context(tmp_path)))
    assert state.status == "inconclusive" and state.postmortem is not None
    assert "Writer model was unavailable" in state.postmortem
    assert not [c for c in llm.calls if c["task"] == "writer"]  # nothing to narrate: no LLM call


def test_graph_postmortem_uses_the_writer_task_and_counts_its_cost(tmp_path: Path) -> None:
    llm = ScriptedLLM([TRIAGE, tool_step("get_recent_deploys", minutes=30), FINAL])
    state = run_incident(ALERT, make_deps(llm, make_context(tmp_path)))
    writer = [c for c in llm.calls if c["task"] == "writer"]
    assert len(writer) == 1 and "Facts:" in writer[0]["messages"][-1]["content"]
    assert state.postmortem is not None and "A bad change broke the service." in state.postmortem
    assert state.usage.llm_calls == 4


def test_an_unparseable_narrative_degrades_instead_of_failing(tmp_path: Path) -> None:
    llm = ScriptedLLM([TRIAGE, tool_step("get_recent_deploys", minutes=30), FINAL])
    llm.writer_reply = "I cannot do that"
    state = run_incident(ALERT, make_deps(llm, make_context(tmp_path)))
    assert state.status == "diagnosed" and state.postmortem is not None
    assert "Writer model was unavailable" in state.postmortem


def test_only_an_approved_fix_goes_on_to_open_a_pr() -> None:
    s = finished()
    assert route_after_postmortem(s) == "open_pr"
    s.review = Review(verdict="escalate", reasons=["needs a human"])
    assert route_after_postmortem(s) == "done"
    s.review, s.fix = None, None
    assert route_after_postmortem(s) == "done"


def test_pr_body_carries_the_postmortem() -> None:
    s = finished()
    s.postmortem = render(s, NARRATIVE)
    body = pr_body(s)
    assert "<summary>Postmortem (draft)</summary>" in body and "## Action items" in body
    assert body.rstrip().endswith("AutoSRE never merges.")


def test_replayed_alert_does_not_poison_time_to_diagnosis_or_timeline() -> None:
    s = finished()
    old = s.alert.model_copy(update={"fired_at": s.alert.fired_at - 400_000})  # recorded long ago
    s = s.model_copy(update={"alert": old})
    ttd = seconds_to_diagnosis(s)
    assert ttd is not None and 0 <= ttd < 120
    assert "replayed recording" in timeline(s)[0]


def test_status_shows_fix_ready_once_a_tested_fix_is_approved() -> None:
    s = finished().model_copy(update={"status": "diagnosed"})
    assert "**Status:** fix_ready" in render(s, None)
