"""Fixer, Reviewer and PR nodes (Day 9).

diagnosed -> fix -> review --approve--> open_pr -> END
              ^       |--revise (attempts left)--+
                      +--escalate / reject / out of attempts--> END (a human takes over)

Rollbacks are mechanical (`git revert`, no LLM). Code patches are written by the Fixer LLM as
search/replace edits, tested in a sandbox container, then reviewed by deterministic guardrails
and an LLM. Config changes, migrations and restarts are only planned: a human approves them.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from agents.fix.guardrails import CODE_KINDS, Verdict, check, decide
from agents.fix.publish import PublishError
from agents.fix.workspace import Workspace, WorkspaceError, safe_name
from agents.llm import InvalidModelOutputError, ask_json
from agents.memory.store import IncidentRecord
from agents.nodes.nodes import AgentDeps
from agents.state import (
    Diagnosis,
    Finding,
    FixEdit,
    FixPlan,
    FixResult,
    IncidentState,
    PullRequest,
    Review,
)
from agents.tracing import Recorder

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"
MAX_FILE_CHARS = 6000
MAX_CONTEXT_FILES = 4


class PatchOut(BaseModel):
    description: str
    edits: list[FixEdit] = Field(min_length=1)


class ReviewOut(BaseModel):
    verdict: Literal["approve", "revise"]
    reasons: list[str] = Field(default_factory=list)


def fixable(state: IncidentState, deps: AgentDeps) -> bool:
    """Only a confident, specific diagnosis is acted on; 'unknown' and unverified are not."""
    d = state.diagnosis
    return bool(
        deps.fix_env
        and d
        and d.fix_class != "none"
        and d.root_cause_service in deps.cfg.tools.services
        and d.confidence >= deps.cfg.fix.min_confidence
    )


# ------------------------------------------------------------------------------------- fixer


def _context_files(ws: Workspace, ref: str | None, service: str) -> list[str]:
    names: list[str] = []
    if ref and ws.has_commit(ref):
        names = [f for f in ws.files_in(ref) if (ws.path / f).is_file()]
    if not names:
        names = sorted(str(p.relative_to(ws.path)) for p in (ws.path / service).rglob("*.py"))
    return names[:MAX_CONTEXT_FILES]


def _fix_messages(
    state: IncidentState, d: Diagnosis, ws: Workspace, system: str
) -> list[dict[str, Any]]:
    ref = d.suspected_change_ref
    parts = [
        f"Incident {state.alert.id}\nService to fix: {d.root_cause_service}\n"
        f"Summary: {d.summary}\nMechanism: {d.mechanism}",
    ]
    if ref and ws.has_commit(ref):
        parts.append(f"Change believed responsible: {ref}\n\n```diff\n{ws.show(ref)}\n```")
    for name in _context_files(ws, ref, d.root_cause_service):
        parts.append(f"Current contents of {name}:\n```\n{ws.read(name, MAX_FILE_CHARS)}\n```")
    if state.review_feedback:
        parts.append(
            "Your previous attempt was not accepted. Fix these problems:\n- "
            + "\n- ".join(state.review_feedback)
        )
    return [{"role": "system", "content": system}, {"role": "user", "content": "\n\n".join(parts)}]


def _attempt(
    state: IncidentState,
    deps: AgentDeps,
    rec: Recorder,
    usage: Any,
    attempt: int,
) -> FixResult:
    env = deps.fix_env
    d = state.diagnosis
    assert env is not None and d is not None
    kind, ref = d.fix_class, d.suspected_change_ref
    plan = FixPlan(kind=kind, service=d.root_cause_service, description=d.summary, ref=ref)
    if kind not in CODE_KINDS:
        return FixResult(plan=plan, attempt=attempt)  # a plan for a human: nothing to build

    key = safe_name(state.alert.id)
    branch = f"{deps.cfg.fix.fix_branch_prefix}{key}"
    try:
        ws = Workspace.clone(env.source, env.workspace_root / key / f"attempt{attempt}", branch)
        if kind == "rollback":
            if not ref:
                raise WorkspaceError("a rollback needs the commit to revert (suspected_change_ref)")
            ws.revert(ref)
            plan = plan.model_copy(update={"description": f"Revert {ref}: {ws.subject(ref)}"})
        else:
            system = (PROMPTS / "fixer.md").read_text()
            patch, _ = ask_json(
                deps.gateway,
                "fixer",
                _fix_messages(state, d, ws, system),
                PatchOut,
                retries=deps.cfg.graph.max_llm_retries,
                max_tokens=deps.cfg.fix.fixer_max_tokens,
                usage=usage,
                recorder=rec,
            )
            plan = plan.model_copy(update={"description": patch.description, "edits": patch.edits})
            ws.apply_edits(patch.edits)
            ws.commit(
                f"fix({d.root_cause_service}): {patch.description}\n\n"
                f"Incident {state.alert.id}. Written by AutoSRE; review before merging."
            )
        tests = env.sandbox.run_tests(ws.path)
        return FixResult(
            plan=plan,
            attempt=attempt,
            workspace=str(ws.path),
            branch=branch,
            base_sha=ws.base_sha,
            head_sha=ws.head(),
            diff=ws.diff()[:20000],
            files=ws.changed_files(),
            changed_lines=ws.changed_lines(),
            tests=tests,
        )
    except (WorkspaceError, InvalidModelOutputError) as exc:
        return FixResult(plan=plan, attempt=attempt, error=str(exc)[:500])


def fix(state: IncidentState, deps: AgentDeps) -> dict[str, Any]:
    d = state.diagnosis
    assert d is not None
    rec = Recorder(deps.tracer)
    usage = state.usage.model_copy()
    attempt = state.fix_attempts + 1
    with rec.span("node", f"fix#{attempt}", f"{d.fix_class} for {d.root_cause_service}") as node:
        result = _attempt(state, deps, rec, usage, attempt)
        node.set(
            output=result.error or f"{result.plan.kind}: {result.plan.description}",
            error=result.error is not None,
        )
    return {
        "fix": result,
        "fix_attempts": attempt,
        "usage": usage,
        "trace": [*state.trace, *rec.events],
    }


# ---------------------------------------------------------------------------------- reviewer


def _llm_review(
    state: IncidentState, deps: AgentDeps, fix_result: FixResult, rec: Recorder, usage: Any
) -> ReviewOut:
    d = state.diagnosis
    assert d is not None and fix_result.tests is not None
    user = (
        f"Diagnosis ({d.root_cause_service}): {d.summary}\nMechanism: {d.mechanism}\n\n"
        f"Proposed change: {fix_result.plan.description}\n\n"
        f"```diff\n{fix_result.diff[:8000]}\n```\n\n"
        f"Sandbox tests: {'passed' if fix_result.tests.passed else 'FAILED'}"
    )
    out, _ = ask_json(
        deps.gateway,
        "reviewer",
        [
            {"role": "system", "content": (PROMPTS / "reviewer.md").read_text()},
            {"role": "user", "content": user},
        ],
        ReviewOut,
        retries=deps.cfg.graph.max_llm_retries,
        max_tokens=deps.cfg.fix.reviewer_max_tokens,
        usage=usage,
        recorder=rec,
    )
    return out


def review(state: IncidentState, deps: AgentDeps) -> dict[str, Any]:
    f, d = state.fix, state.diagnosis
    assert f is not None and d is not None
    rec = Recorder(deps.tracer)
    usage = state.usage.model_copy()
    kind = f.plan.kind
    with rec.span("node", f"review#{f.attempt}", f.plan.description) as node:
        findings: list[Finding] = []
        verdict: Verdict
        if f.error:
            verdict, reasons = ("revise" if kind == "code_patch" else "escalate"), [f.error]
        else:
            findings = check(f, d.root_cause_service, deps.cfg)
            verdict, reasons = decide(findings, kind)
            if verdict == "revise" and f.tests and f.tests.ran and not f.tests.passed:
                reasons.append(f"test output (failures):\n{f.tests.output[-2000:]}")
            if verdict == "approve" and kind == "code_patch":
                try:
                    judged = _llm_review(state, deps, f, rec, usage)
                    verdict, reasons = judged.verdict, judged.reasons
                except InvalidModelOutputError as exc:
                    # an unavailable reviewer is not a rubber stamp
                    verdict, reasons = "escalate", [f"LLM review unavailable: {exc}"[:300]]
        out_of_attempts = (
            verdict == "revise" and state.fix_attempts >= deps.cfg.graph.max_fix_attempts
        )
        status = {
            "approve": state.status,
            "revise": "fix_failed" if out_of_attempts else state.status,
            "escalate": "needs_approval",
            "reject": "fix_failed",
        }[verdict]
        node.set(output=f"{verdict}: {'; '.join(reasons)[:300]}", error=verdict in ("reject",))
    return {
        "review": Review(verdict=verdict, reasons=reasons, findings=findings),
        "review_feedback": reasons if verdict == "revise" else [],
        "status": status,
        "usage": usage,
        "trace": [*state.trace, *rec.events],
    }


# ------------------------------------------------------------------------------------- PR


def pr_body(state: IncidentState) -> str:
    d, f, r = state.diagnosis, state.fix, state.review
    assert d is not None and f is not None
    lines = [
        f"## Incident `{state.alert.id}`",
        f"**Service:** {d.root_cause_service}  ·  **Confidence:** {d.confidence:.2f}"
        + (f"  ·  **Severity:** {state.triage.severity}" if state.triage else ""),
        "",
        "### Root cause",
        d.summary,
        "",
        d.mechanism,
        "",
        "### Evidence",
        *[f"- {e}" for e in d.evidence],
        "",
        f"### Fix ({f.plan.kind})",
        f.plan.description,
        "",
        f"Files: {', '.join(f'`{x}`' for x in f.files)} ({f.changed_lines} changed lines)",
        "",
        "### Verification",
    ]
    if f.tests:
        verdict = "passed" if f.tests.passed else "FAILED"
        lines.append(
            f"- Tests in a sandbox container (no network, 256 MB): **{verdict}** "
            f"({f.tests.duration_s}s)"
        )
    if r:
        lines += [
            f"- Guardrail `{x.rule}`: {'✅' if x.passed else '❌'} {x.detail}" for x in r.findings
        ]
        lines.append(f"- Reviewer verdict: **{r.verdict}**")
    if state.postmortem:
        lines += [
            "",
            "<details><summary>Postmortem (draft)</summary>",
            "",
            state.postmortem,
            "",
            "</details>",
        ]
    lines += [
        "",
        "---",
        "Opened automatically by AutoSRE. This PR targets the branch holding the code that was "
        "deployed when the incident fired. A human must review and merge it: AutoSRE never merges.",
    ]
    return "\n".join(lines)


def open_pr(state: IncidentState, deps: AgentDeps) -> dict[str, Any]:
    f, d = state.fix, state.diagnosis
    assert f is not None and d is not None and deps.fix_env is not None
    rec = Recorder(deps.tracer)
    publisher = deps.fix_env.publisher
    error = state.error
    publish_failed = False
    with rec.span("node", "open_pr", f.plan.description) as node:
        if not deps.cfg.fix.open_prs or publisher is None:
            pr = PullRequest(
                opened=False,
                branch=f.branch,
                reason="PRs are disabled in config"
                if not deps.cfg.fix.open_prs
                else "no GITHUB_TOKEN / GITHUB_FIX_REPO set: stopped at a tested local branch",
            )
            status = "fix_ready"
        else:
            title = f"[AutoSRE] {f.plan.description}"[:200]
            try:
                pr = publisher.publish(f, state.alert.id, title, pr_body(state))
                status = "pr_opened"
            except PublishError as exc:
                pr = PullRequest(opened=False, branch=f.branch, reason=str(exc))
                status, error = "fix_ready", f"{state.error + '; ' if state.error else ''}{exc}"
                publish_failed = True
        node.set(output=pr.url or pr.reason, error=publish_failed)
    return {
        "pr": pr,
        "status": status,
        "error": error,
        "trace": [*state.trace, *rec.events],
    }


# ---------------------------------------------------------------------------------- routing


def remember(state: IncidentState, deps: AgentDeps) -> dict[str, Any]:
    """Store the incident in memory, but only when the fix was tested and approved."""
    f, d = state.fix, state.diagnosis
    if (
        deps.memory is None
        or not deps.cfg.memory.enabled
        or f is None
        or d is None
        or state.status not in ("fix_ready", "pr_opened")
        or not (f.tests and f.tests.ran and f.tests.passed)
    ):
        return {"remembered": False}
    rec = Recorder(deps.tracer)
    with rec.span("node", "remember", state.alert.id) as node:
        ok = deps.memory.remember(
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
        node.set(output="stored" if ok else "not stored", error=not ok)
    return {"remembered": ok, "trace": [*state.trace, *rec.events]}


def route_after_review(state: IncidentState, deps: AgentDeps) -> str:
    r = state.review
    if r is None:
        return "done"
    if r.verdict == "approve":
        return "open_pr"
    if r.verdict == "revise" and state.fix_attempts < deps.cfg.graph.max_fix_attempts:
        return "fix"
    return "done"
