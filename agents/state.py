"""Typed incident state shared by every node of the LangGraph graph."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Severity = Literal["sev1", "sev2", "sev3"]
FixClass = Literal["rollback", "config_change", "code_patch", "migration", "restart", "none"]
Status = Literal["new", "triaged", "investigating", "diagnosed", "inconclusive"]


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


class IncidentState(BaseModel):
    alert: Alert
    status: Status = "new"
    triage: TriageResult | None = None
    transcript: list[dict[str, str]] = Field(default_factory=list)  # Investigator chat history
    tool_calls: list[ToolCall] = Field(default_factory=list)
    steps: int = 0
    diagnosis: Diagnosis | None = None
    usage: Usage = Field(default_factory=Usage)
    trace: list[TraceEvent] = Field(default_factory=list)
    error: str | None = None
