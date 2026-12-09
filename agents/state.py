"""Typed incident state shared by every node of the LangGraph graph."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Severity = Literal["sev1", "sev2", "sev3"]
FixClass = Literal["rollback", "config_change", "code_patch", "migration", "restart", "none"]
Status = Literal[
    "new",
    "triaged",
    "investigating",
    "diagnosed",
    "inconclusive",
    "fix_ready",  # a reviewed, tested fix exists but no PR was opened (no token / PRs disabled)
    "needs_approval",  # the fix needs a human (config change, migration, restart, or a risky diff)
    "fix_failed",  # no acceptable fix within the attempt budget
    "pr_opened",
]


class Alert(BaseModel):
    """What woke us up. `as_of` is the moment the investigation looks at (unix seconds)."""

    id: str
    title: str
    description: str = ""
    service: str | None = None  # the service the alert fired on, which is often only a symptom
    fired_at: float
    as_of: float


class TriageResult(BaseModel):
    severity: Severity
    suspected_services: list[str]
    hypothesis: str = Field(description="one-sentence first guess, to be confirmed or refuted")
    first_checks: list[str] = Field(default_factory=list)
    ml_hint: str | None = Field(
        default=None, description="root-cause ranker output the triage was given (hybrid mode)"
    )


class ToolCall(BaseModel):
    id: str  # t1, t2, ... the Investigator cites these as evidence
    tool: str
    args: dict[str, Any]
    observation: str
    error: bool = False
    duration_ms: int = 0


class Diagnosis(BaseModel):
    root_cause_service: str = Field(
        description="service that must be changed to fix it, or 'unknown'"
    )
    summary: str = Field(description="one or two sentences for a human on call")
    mechanism: str = Field(description="what is wrong and how it produces the symptoms")
    evidence: list[str] = Field(
        description="observations that support it, each citing a tool call id like [t3]"
    )
    fix_class: FixClass
    confidence: float = Field(ge=0, le=1)
    suspected_change_ref: str | None = Field(
        default=None, description="deploy ref (commit sha or config-xxxx) believed responsible"
    )


class Usage(BaseModel):
    llm_calls: int = 0
    cached_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    llm_latency_ms: int = 0


class TraceEvent(BaseModel):
    kind: Literal["node", "llm", "tool"]
    name: str
    started_at: float
    duration_ms: int
    input: str = ""
    output: str = ""
    model: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    error: bool = False


class FixEdit(BaseModel):
    """One search/replace in one file. `old` must occur exactly once (checked before applying)."""

    path: str
    old: str
    new: str


class FixPlan(BaseModel):
    kind: FixClass
    service: str
    description: str
    ref: str | None = None  # the change being reverted or patched
    edits: list[FixEdit] = Field(default_factory=list)  # code_patch only


class TestRun(BaseModel):
    __test__ = False  # not a pytest class

    ran: bool
    passed: bool
    output: str = ""
    duration_s: float = 0.0


class FixResult(BaseModel):
    """What the workspace holds after one Fixer attempt."""

    plan: FixPlan
    attempt: int = 1
    workspace: str | None = None
    branch: str | None = None
    base_sha: str | None = None
    head_sha: str | None = None
    diff: str = ""
    files: list[str] = Field(default_factory=list)
    changed_lines: int = 0
    tests: TestRun | None = None
    error: str | None = None  # the attempt could not produce a change (edit did not apply, ...)


class Finding(BaseModel):
    rule: str
    passed: bool
    detail: str


class Review(BaseModel):
    verdict: Literal["approve", "revise", "escalate", "reject"]
    reasons: list[str] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)


class PullRequest(BaseModel):
    opened: bool
    url: str | None = None
    number: int | None = None
    branch: str | None = None
    base_branch: str | None = None
    reason: str = ""  # why no PR was opened, when opened is False


class IncidentState(BaseModel):
    alert: Alert
    status: Status = "new"
    triage: TriageResult | None = None
    transcript: list[dict[str, str]] = Field(default_factory=list)  # Investigator chat history
    tool_calls: list[ToolCall] = Field(default_factory=list)
    steps: int = 0
    diagnosis: Diagnosis | None = None
    fix: FixResult | None = None
    fix_attempts: int = 0
    review: Review | None = None
    memory_hint: str | None = None  # similar past incidents shown to the Investigator
    remembered: bool = False  # this incident was stored in memory at the end of the run
    review_feedback: list[str] = Field(default_factory=list)  # what the next attempt must address
    pr: PullRequest | None = None
    postmortem: str | None = None  # markdown, written at the end of every run
    usage: Usage = Field(default_factory=Usage)
    trace: list[TraceEvent] = Field(default_factory=list)
    error: str | None = None
