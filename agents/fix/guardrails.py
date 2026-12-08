"""Deterministic guardrails for a proposed fix. These run before (and regardless of) any LLM review.

A guardrail is code, not a prompt: a model cannot be talked out of it.
"""

from __future__ import annotations

from typing import Literal

from agents.config import AgentsConfig
from agents.state import Finding, FixResult

# What each kind of fix means in terms of the actions named in configs/agents.yaml.
ACTION_FOR = {
    "rollback": "open_pull_request",  # we only propose the revert; merging is a separate action
    "code_patch": "open_pull_request",
    "config_change": "change_config",
    "migration": "run_migration",
    "restart": "restart_service",
}
CODE_KINDS = {"rollback", "code_patch"}
Verdict = Literal["approve", "revise", "escalate", "reject"]


def added_text(diff: str) -> str:
    return "\n".join(
        line[1:]
        for line in diff.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    )


def check(fix: FixResult, service: str, cfg: AgentsConfig) -> list[Finding]:
    g, lim = cfg.guardrails, cfg.fix.limits
    kind = fix.plan.kind
    findings: list[Finding] = []

    hits = [p for p in g.blocked_patterns if p.lower() in added_text(fix.diff).lower()]
    findings.append(
        Finding(
            rule="blocked_patterns", passed=not hits, detail=f"found {hits}" if hits else "none"
        )
    )

    action = ACTION_FOR.get(kind, "unknown")
    if action in g.auto_approved:
        ok, detail = True, f"{action} is auto-approved"
    elif action in g.require_approval:
        ok, detail = False, f"{action} needs human approval"
    else:
        ok, detail = False, f"{action} is not an allowed action"
    findings.append(Finding(rule="action_policy", passed=ok, detail=detail))

    if kind in CODE_KINDS:
        findings.append(
            Finding(
                rule="has_change",
                passed=bool(fix.diff.strip()),
                detail=f"{len(fix.files)} file(s), {fix.changed_lines} changed line(s)",
            )
        )
        allowed = (f"{service}/", "common/", "tests/")
        outside = [f for f in fix.files if not f.startswith(allowed)]
        findings.append(
            Finding(
                rule="scope",
                passed=not outside,
                detail=f"outside {service}/, common/, tests/: {outside}" if outside else "in scope",
            )
        )
        small = len(fix.files) <= lim.max_files and fix.changed_lines <= lim.max_changed_lines
        findings.append(
            Finding(
                rule="size",
                passed=small,
                detail=f"{len(fix.files)} files / {fix.changed_lines} lines "
                f"(limit {lim.max_files} / {lim.max_changed_lines})",
            )
        )
        t = fix.tests
        findings.append(
            Finding(
                rule="tests",
                passed=bool(t and t.ran and t.passed),
                detail="not run" if not (t and t.ran) else ("passed" if t.passed else "failed"),
            )
        )
    return findings


def decide(findings: list[Finding], kind: str) -> tuple[Verdict, list[str]]:
    """Map findings to a verdict. Order matters: blocked content beats everything."""
    failed = {f.rule: f for f in findings if not f.passed}
    reasons = [f"{f.rule}: {f.detail}" for f in failed.values()]
    if "blocked_patterns" in failed:
        return "reject", reasons
    if kind not in CODE_KINDS:
        # No executor for these yet: they are plans a human approves (Day 10 approval endpoint).
        return "escalate", reasons or [f"{kind} fixes are applied only after human approval"]
    if "action_policy" in failed:
        return (
            "escalate" if "needs human" in failed["action_policy"].detail else "reject"
        ), reasons
    if "has_change" in failed:
        return "revise", reasons
    if "tests" in failed:
        # A failing test on a patch is feedback for the next attempt; on a plain revert it means
        # something else depends on the reverted code, which a human should look at.
        return ("revise" if kind == "code_patch" else "escalate"), reasons
    if failed:  # scope or size
        return "escalate", reasons
    return "approve", []
