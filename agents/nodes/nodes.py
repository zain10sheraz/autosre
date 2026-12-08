"""Graph nodes: triage, one investigation step, and the forced conclusion."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from agents.config import AgentsConfig
from agents.fix.env import FixEnv
from agents.llm import Completer, InvalidModelOutputError, ask_json
from agents.memory.store import PastIncidents
from agents.state import Diagnosis, IncidentState, Severity, ToolCall, TriageResult, Usage
from agents.tools.base import ToolRegistry
from agents.tracing import Recorder, Span, Tracer

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"


@dataclass
class AgentDeps:
    gateway: Completer
    registry: ToolRegistry
    cfg: AgentsConfig
    tracer: Tracer
    fix_env: FixEnv | None = None  # None: the graph stops after the diagnosis (Day 8 behaviour)
    memory: PastIncidents | None = None  # None: no incident memory


class TriageOut(BaseModel):
    severity: Severity
    suspected_services: list[str] = Field(default_factory=list)
    hypothesis: str
    first_checks: list[str] = Field(default_factory=list)


class Step(BaseModel):
    """One Investigator decision: call a tool, or finish with a diagnosis."""

    thought: str = ""
    action: Literal["tool", "final"]
    tool: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)
    diagnosis: Diagnosis | None = None

    @model_validator(mode="before")
    @classmethod
    def _forgive_action(cls, data: Any) -> Any:
        """Small models sometimes write the probe name into "action": read that as a request."""
        if isinstance(data, dict):
            name = data.get("action")
            if (
                isinstance(name, str)
                and name not in ("tool", "final")
                and data.get("diagnosis") is None
                and data.get("tool") in (None, "", name)
            ):
                return {**data, "action": "tool", "tool": name}
        return data

    @model_validator(mode="after")
    def _complete(self) -> Step:
        if self.action == "tool" and not self.tool:
            raise ValueError("action 'tool' needs a 'tool' name")
        if self.action == "final" and self.diagnosis is None:
            raise ValueError("action 'final' needs a 'diagnosis' object")
        return self


CITATION = re.compile(r"\[(t\d+)\]")
READ_CHANGE_TOOLS = {"git_diff", "get_service_config"}
CHANGE_FIXES = {"rollback", "code_patch", "config_change"}


def ungrounded(diagnosis: Diagnosis, calls: list[ToolCall], min_probes: int = 0) -> str | None:
    """Why a final answer must be rejected (None if it is grounded in probe results we hold).

    A model that answers before looking, or cites results that do not exist, is making evidence
    up; one that says "unknown" after a single probe has given up, not investigated. The loop
    refuses such answers and tells the model what is wrong.
    """
    if not calls:
        return "You have not requested any probe yet, so you have no evidence. Request a probe."
    if diagnosis.root_cause_service == "unknown" and len(calls) < min_probes:
        # Seen live: memory_leak answered "unknown" after one get_recent_deploys, 6 steps unspent.
        return (
            f"You have run {len(calls)} probe(s) and are giving up. Before you conclude "
            f"'unknown', run at least {min_probes}: check the metrics and logs of the suspected "
            "services for what is actually abnormal."
        )
    if (
        diagnosis.suspected_change_ref
        and diagnosis.fix_class in CHANGE_FIXES
        and not any(c.tool in READ_CHANGE_TOOLS and not c.error for c in calls)
    ):
        # Timing alone is weak evidence, and the mechanism would be a guess (seen live: a
        # "global slice" invented for a Python service). Make the model read what changed.
        return (
            f"You blame change {diagnosis.suspected_change_ref} but have not read it. Request "
            "git_diff (code change) or get_service_config (config change) to confirm what it "
            "changed, then give your diagnosis citing that result."
        )
    known = {c.id for c in calls}
    missing = sorted({c for e in diagnosis.evidence for c in CITATION.findall(e)} - known)
    if missing:
        return (
            f"Your evidence cites {missing}, which you never received. Cite only results you "
            f"have: {sorted(known)}."
        )
    return None


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


def _alert_text(state: IncidentState) -> str:
    a = state.alert
    return (
        f"Incident {a.id}\nAlert: {a.title}\nDetails: {a.description or '(none)'}\n"
        f"Alerting service: {a.service or 'not identified'}\nTime: {iso(a.as_of)}"
    )


# ------------------------------------------------------------------------------------- triage


def past_incident_hint(state: IncidentState, t: TriageResult, deps: AgentDeps) -> str | None:
    """Similar verified past incidents, as a hint. The query includes the triage hypothesis:
    alerts alone look alike across incident kinds (measured), the hypothesis tells them apart."""
    if deps.memory is None or not deps.cfg.memory.enabled:
        return None
    query = f"{_alert_text(state)}\n{t.hypothesis}\n{t.ml_hint or ''}"
    hits = deps.memory.hits(query, deps.cfg.memory.top_k_past_incidents)
    if not hits:
        return None
    lines = [
        f"- similarity {h.similarity:.2f}: {h.record.service}: {h.record.root_cause} "
        f"Mechanism: {h.record.mechanism} Fix: {h.record.fix_class}, {h.record.resolution}"
        for h in hits
    ]
    return (
        "Similar past incidents (fixes that were tested and approved; a hint, not proof: "
        "check that the cause really applies here before reusing it):\n" + "\n".join(lines)
    )


def triage(state: IncidentState, deps: AgentDeps) -> dict[str, Any]:
    rec = Recorder(deps.tracer)
    usage = state.usage.model_copy()
    with rec.span("node", "triage", _alert_text(state)) as node:
        hint: str | None = None
        if deps.cfg.graph.use_ml_tools and "rank_root_causes" in deps.registry.names():
            with rec.span("tool", "rank_root_causes", "prefetch for triage") as tool:
                hint, failed = deps.registry.call("rank_root_causes", {})
                tool.set(output=hint, error=failed)
            hint = None if failed else hint
        user = _alert_text(state) + (f"\n\nML root-cause ranker (hint):\n{hint}" if hint else "")
        try:
            out, _ = ask_json(
                deps.gateway,
                "triage",
                [
                    {"role": "system", "content": (PROMPTS / "triage.md").read_text()},
                    {"role": "user", "content": user},
                ],
                TriageOut,
                retries=deps.cfg.graph.max_llm_retries,
                max_tokens=deps.cfg.llm.triage_max_tokens,
                usage=usage,
                recorder=rec,
            )
        except InvalidModelOutputError as exc:
            node.set(output=str(exc), error=True)
            return {
                "status": "triaged",
                "triage": TriageResult(
                    severity="sev2", suspected_services=[], hypothesis="triage failed", ml_hint=hint
                ),
                "error": str(exc),
                "usage": usage,
                "trace": [*state.trace, *rec.events],
            }
        triage_result = TriageResult(**out.model_dump(), ml_hint=hint)
        memory_hint = past_incident_hint(state, triage_result, deps)
        node.set(output=triage_result.model_dump_json())
    return {
        "status": "triaged",
        "triage": triage_result,
        "memory_hint": memory_hint,
        "usage": usage,
        "trace": [*state.trace, *rec.events],
    }


# ------------------------------------------------------------------------------- investigator


def _system_prompt(state: IncidentState, deps: AgentDeps) -> str:
    return (
        (PROMPTS / "investigator.md")
        .read_text()
        .replace("{max_steps}", str(deps.cfg.graph.max_investigation_steps))
        .replace("{tools}", deps.registry.describe())
        .replace("{as_of_iso}", iso(state.alert.as_of))
    )


def _opening_message(state: IncidentState) -> str:
    t = state.triage
    parts = [_alert_text(state)]
    if t:
        parts.append(
            f"Triage: {t.severity}; suspected {t.suspected_services or 'unknown'}; "
            f"hypothesis: {t.hypothesis}; first checks: {t.first_checks}"
        )
        if t.ml_hint:
            parts.append(f"ML root-cause ranker (hint, verify it):\n{t.ml_hint}")
    if state.memory_hint:
        parts.append(state.memory_hint)
    parts.append("Investigate and diagnose.")
    return "\n\n".join(parts)


def investigate_step(state: IncidentState, deps: AgentDeps) -> dict[str, Any]:
    """One LLM decision. A tool request is executed and appended; 'final' ends the loop."""
    rec = Recorder(deps.tracer)
    usage = state.usage.model_copy()
    transcript = list(state.transcript) or [{"role": "user", "content": _opening_message(state)}]
    with rec.span("node", f"investigate#{state.steps + 1}", transcript[-1]["content"]) as node:
        update = _decide(state, deps, rec, usage, node, transcript)
    # Built after the span has closed, so the node's own event is part of the trace.
    return {**update, "usage": usage, "trace": [*state.trace, *rec.events]}


def _decide(
    state: IncidentState,
    deps: AgentDeps,
    rec: Recorder,
    usage: Usage,
    node: Span,
    transcript: list[dict[str, Any]],
) -> dict[str, Any]:
    calls = list(state.tool_calls)
    base: dict[str, Any] = {"status": "investigating"}
    try:
        step, raw = ask_json(
            deps.gateway,
            "investigator",
            [{"role": "system", "content": _system_prompt(state, deps)}, *transcript],
            Step,
            retries=deps.cfg.graph.max_llm_retries,
            max_tokens=deps.cfg.llm.investigator_max_tokens,
            usage=usage,
            recorder=rec,
        )
    except InvalidModelOutputError as exc:
        node.set(output=str(exc), error=True)
        # A failed step (provider outage, junk replies) costs one step but does not abort: the next
        # try may work, and aborting would hand the answer to `conclude`, which has no probes to
        # check it against (seen live: a 503 burst turned a 1-probe run into an unchecked answer).
        return {**base, "error": str(exc), "steps": state.steps + 1}

    if step.action == "final" and step.diagnosis is not None:
        rejection = ungrounded(
            step.diagnosis,
            calls,
            min_probes=min(
                deps.cfg.graph.min_probes_before_unknown, deps.cfg.graph.max_investigation_steps
            ),
        )
        if rejection is None:
            node.set(output=step.diagnosis.model_dump_json())
            return {
                "status": "diagnosed",
                "diagnosis": step.diagnosis,
                "transcript": [*transcript, {"role": "assistant", "content": raw}],
            }
        # Refused: costs one step, so a stubborn model still ends at the budget.
        node.set(output=f"rejected final answer: {rejection}", error=True)
        return {
            **base,
            "steps": state.steps + 1,
            "transcript": [
                *transcript,
                {"role": "assistant", "content": raw},
                {"role": "user", "content": rejection},
            ],
        }

    call_id = f"t{len(calls) + 1}"
    assert step.tool is not None
    seen = next(
        (c for c in calls if c.tool == step.tool and c.args == step.args and not c.error), None
    )
    if seen is not None:
        observation, failed, duration = (
            f"You already ran exactly this call: see [{seen.id}]. Try something different "
            "or give your final diagnosis.",
            False,
            0,
        )
    else:
        with rec.span("tool", step.tool, json.dumps(step.args, default=str)) as tool:
            observation, failed = deps.registry.call(step.tool, step.args)
            tool.set(output=observation, error=failed)
        duration = rec.events[-1].duration_ms
    calls.append(
        ToolCall(
            id=call_id,
            tool=step.tool,
            args=step.args,
            observation=observation,
            error=failed,
            duration_ms=duration,
        )
    )
    left = deps.cfg.graph.max_investigation_steps - (state.steps + 1)
    feedback = f"[{call_id}] {step.tool} -> {observation}\n(probe requests left: {left})"
    node.set(output=feedback)
    return {
        **base,
        "steps": state.steps + 1,
        "tool_calls": calls,
        "transcript": [
            *transcript,
            {"role": "assistant", "content": raw},
            {"role": "user", "content": feedback},
        ],
    }


def conclude(state: IncidentState, deps: AgentDeps) -> dict[str, Any]:
    """Budget spent without a diagnosis: demand the best final answer, else report inconclusive."""
    rec = Recorder(deps.tracer)
    usage = state.usage.model_copy()
    transcript = [
        *state.transcript,
        {
            "role": "user",
            "content": "Your probe budget is spent. Reply now with action 'final' and your best "
            "diagnosis from the results so far (lower the confidence if unsure).",
        },
    ]
    with rec.span("node", "conclude", transcript[-1]["content"]) as node:
        update = _force_final(state, deps, rec, usage, node, transcript)
    return {**update, "usage": usage, "trace": [*state.trace, *rec.events]}


def _force_final(
    state: IncidentState,
    deps: AgentDeps,
    rec: Recorder,
    usage: Usage,
    node: Span,
    transcript: list[dict[str, Any]],
) -> dict[str, Any]:
    try:
        step, _ = ask_json(
            deps.gateway,
            "investigator",
            [{"role": "system", "content": _system_prompt(state, deps)}, *transcript],
            Step,
            retries=deps.cfg.graph.max_llm_retries,
            max_tokens=deps.cfg.llm.investigator_max_tokens,
            usage=usage,
            recorder=rec,
        )
        if step.diagnosis is None:
            raise InvalidModelOutputError("no diagnosis in the final reply")
        diagnosis = step.diagnosis
        if (problem := ungrounded(diagnosis, state.tool_calls)) is not None:
            # No steps left to ask again: keep the answer but mark it and cap the confidence, so
            # nothing downstream (Fixer, benchmark) mistakes it for a verified diagnosis.
            diagnosis = diagnosis.model_copy(
                update={
                    "confidence": min(diagnosis.confidence, 0.3),
                    "evidence": [*diagnosis.evidence, f"UNVERIFIED: {problem}"],
                }
            )
        node.set(output=diagnosis.model_dump_json())
        return {"status": "diagnosed", "diagnosis": diagnosis}
    except InvalidModelOutputError as exc:
        node.set(output=str(exc), error=True)
        return {
            "status": "inconclusive",
            "diagnosis": Diagnosis(
                root_cause_service="unknown",
                summary="The investigation did not reach a diagnosis.",
                mechanism="",
                evidence=[],
                fix_class="none",
                confidence=0.0,
            ),
            "error": state.error or str(exc),
        }
