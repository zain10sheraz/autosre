"""Blameless postmortem for every incident the agents handled.

Facts (timeline, evidence, fix, checks, cost) come straight from the incident state, so they can
never be hallucinated. Only the narrative (summary, impact, what went well/poorly, action items)
is written by the Writer LLM, from those facts. If the LLM is unavailable the postmortem is still
produced, with the narrative marked as missing.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from agents.llm import InvalidModelOutputError, ask_json
from agents.nodes.nodes import AgentDeps
from agents.state import IncidentState, Usage
from agents.tracing import Recorder

PROMPTS = Path(__file__).resolve().parent / "prompts"
EXCERPT = 160


class Narrative(BaseModel):
    summary: str
    impact: str
    went_well: list[str] = Field(default_factory=list)
    went_poorly: list[str] = Field(default_factory=list)
    action_items: list[str] = Field(default_factory=list, max_length=6)


def _clock(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%H:%M:%S")


def _one_line(text: str, limit: int = EXCERPT) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def _run_start(state: IncidentState) -> float | None:
    return min((e.started_at for e in state.trace), default=None)


def alert_clock_is_live(state: IncidentState) -> bool:
    """False for replayed incidents: the alert time is recorded data time, not this run clock."""
    start = _run_start(state)
    return start is None or 0 <= start - state.alert.fired_at <= 3600


def timeline(state: IncidentState) -> list[str]:
    """Alert, then one line per graph node, in time order (UTC)."""
    title = _one_line(state.alert.title)
    lines = (
        [f"- `{_clock(state.alert.fired_at)}` alert fired: {title}"]
        if alert_clock_is_live(state)
        else [f"- alert received (replayed recording): {title}"]
    )
    for e in sorted((e for e in state.trace if e.kind == "node"), key=lambda e: e.started_at):
        tail = f": {_one_line(e.output, 110)}" if e.output else ""
        mark = " (failed)" if e.error else ""
        lines.append(
            f"- `{_clock(e.started_at)}` {e.name}{mark} ({e.duration_ms / 1000:.1f}s){tail}"
        )
    return lines


def seconds_to_diagnosis(state: IncidentState) -> float | None:
    """From the alert (or, for a replayed alert, the start of the agent run) to the end of the
    last investigation step. None if nothing was run."""
    ends = [
        e.started_at + e.duration_ms / 1000
        for e in state.trace
        if e.kind == "node" and e.name.startswith(("investigate", "conclude"))
    ]
    if not ends:
        return None
    start = state.alert.fired_at if alert_clock_is_live(state) else _run_start(state)
    return round(max(ends) - (start or 0.0), 1)


def outcome(state: IncidentState) -> str:
    """Status for the report. The postmortem is written before the PR step sets the final status,
    so a tested, approved fix is shown as fix_ready instead of the stale 'diagnosed'."""
    approved = state.review is not None and state.review.verdict == "approve"
    tested = state.fix is not None and state.fix.tests is not None and state.fix.tests.passed
    if state.status == "diagnosed" and approved and tested:
        return "fix_ready"
    return str(state.status)


def facts(state: IncidentState) -> str:
    """Everything the Writer may use, as plain text."""
    a, d, f, r = state.alert, state.diagnosis, state.fix, state.review
    out = [
        f"Incident {a.id}: {a.title}. {a.description}",
        f"Alerting service: {a.service or 'not identified'}. Final status: {state.status}.",
    ]
    if state.triage:
        out.append(f"Triage: {state.triage.severity}; first hypothesis: {state.triage.hypothesis}")
    out.append(
        f"Investigation: {state.steps} steps, {len(state.tool_calls)} tool calls: "
        + ", ".join(sorted({c.tool for c in state.tool_calls}))
    )
    if d:
        verified = "UNVERIFIED (forced after the step budget) " if "UNVERIFIED" in d.summary else ""
        out += [
            f"Diagnosis {verified}(confidence {d.confidence:.2f}): service {d.root_cause_service}; "
            f"{d.summary}",
            f"Mechanism: {d.mechanism}",
            f"Suspected change: {d.suspected_change_ref or 'none'}. Fix class: {d.fix_class}.",
            *[f"Evidence: {e}" for e in d.evidence],
        ]
    if f:
        out.append(f"Fix ({f.plan.kind}, attempt {f.attempt}): {f.plan.description}")
        if f.tests:
            out.append(
                f"Sandbox tests: {'passed' if f.tests.passed else 'FAILED'}"
                if f.tests.ran
                else "Sandbox tests did not run."
            )
        if f.error:
            out.append(f"Fix error: {_one_line(f.error, 300)}")
    if r:
        out.append(f"Reviewer verdict: {r.verdict}. {'; '.join(r.reasons)[:300]}")
    if state.pr:
        out.append(
            f"Pull request: {state.pr.url}"
            if state.pr.opened
            else f"No pull request opened: {state.pr.reason}"
        )
    if state.error:
        out.append(f"Errors during the run: {_one_line(state.error, 300)}")
    return "\n".join(out)


def _narrative(
    state: IncidentState, deps: AgentDeps, rec: Recorder, usage: Usage
) -> Narrative | None:
    try:
        out, _ = ask_json(
            deps.gateway,
            "writer",
            [
                {"role": "system", "content": (PROMPTS / "postmortem.md").read_text()},
                {"role": "user", "content": f"Facts:\n{facts(state)}"},
            ],
            Narrative,
            retries=deps.cfg.graph.max_llm_retries,
            max_tokens=deps.cfg.llm.writer_max_tokens,
            usage=usage,
            recorder=rec,
        )
    except InvalidModelOutputError:
        return None  # the failed attempts are still counted in `usage`
    return out


def _bullets(items: list[str], empty: str = "-") -> list[str]:
    return [f"- {i}" for i in items] or [empty]


def render(state: IncidentState, n: Narrative | None) -> str:
    d, f = state.diagnosis, state.fix
    ttd = seconds_to_diagnosis(state)
    head = [
        f"# Postmortem: {state.alert.title} ({state.alert.id})",
        "",
        f"**Status:** {outcome(state)}"
        + (f"  ·  **Service:** {d.root_cause_service}" if d else "")
        + (f"  ·  **Severity:** {state.triage.severity}" if state.triage else "")
        + (f"  ·  **Time to diagnosis:** {ttd}s" if ttd is not None else ""),
        "",
    ]
    narrative = (
        [
            "## Summary",
            n.summary,
            "",
            "## Impact",
            n.impact,
            "",
        ]
        if n
        else ["## Summary", "_The Writer model was unavailable; only recorded facts follow._", ""]
    )
    body = ["## Timeline (UTC)", *timeline(state), ""]
    if d:
        body += [
            "## Root cause",
            d.summary,
            "",
            d.mechanism,
            "",
            "### Evidence",
            *_bullets(d.evidence),
            "",
        ]
    if f:
        files = ", ".join(f"`{x}`" for x in f.files) or "no files"
        body += ["## Resolution", f"{f.plan.kind}: {f.plan.description}", "", f"Files: {files}", ""]
    if n:
        body += [
            "## What went well",
            *_bullets(n.went_well),
            "",
            "## What went poorly",
            *_bullets(n.went_poorly),
            "",
            "## Action items",
            *_bullets(n.action_items),
            "",
        ]
    u = state.usage
    foot = (
        f"_Agent run: {u.llm_calls} LLM calls ({u.cached_calls} cached), "
        f"{u.prompt_tokens + u.completion_tokens} tokens, ${u.cost_usd:.4f}. "
        "Facts come from the recorded run; the narrative is written by an LLM from those facts._"
    )
    return "\n".join([*head, *narrative, *body, foot])


def postmortem(state: IncidentState, deps: AgentDeps) -> dict[str, Any]:
    """Graph node. Runs on every ending, because an inconclusive run is also worth recording."""
    rec = Recorder(deps.tracer)
    usage = state.usage.model_copy()
    with rec.span("node", "postmortem", state.alert.id) as node:
        # The narrative needs a cause to talk about; 'unknown' records the facts only (no LLM call).
        d = state.diagnosis
        has_cause = d is not None and d.root_cause_service != "unknown"
        n = _narrative(state, deps, rec, usage) if has_cause else None
        text = render(state, n)
        node.set(output=f"{len(text)} chars" + ("" if has_cause else ", facts only"))
    return {"postmortem": text, "usage": usage, "trace": [*state.trace, *rec.events]}
