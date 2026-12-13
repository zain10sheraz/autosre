"""Request/response models and the stored incident record of the control-plane API."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

from agents.state import IncidentState

RunStatus = Literal["queued", "running", "done", "failed"]
Decision = Literal["approved", "rejected"]
ActionKind = Literal["publish_pr", "restart", "manual"]


def now() -> float:
    return datetime.now(UTC).timestamp()


class StartRequest(BaseModel):
    """Start an investigation. With no title the API builds the alert from Prometheus."""

    title: str | None = Field(default=None, max_length=200)
    description: str = Field(default="", max_length=2000)
    service: str | None = Field(default=None, max_length=64)


class DecisionRequest(BaseModel):
    reviewer: str = Field(min_length=1, max_length=80)
    comment: str = Field(default="", max_length=1000)


class AuditEvent(BaseModel):
    ts: float = Field(default_factory=now)
    actor: str
    action: str
    detail: str = ""


class Approval(BaseModel):
    decision: Decision
    reviewer: str
    comment: str = ""
    decided_at: float = Field(default_factory=now)
    action: ActionKind | None = None  # what approving did (None when rejected)
    outcome: str = ""  # PR url, "restarted payments", or a note for the human who must act
    ok: bool = True


class IncidentRow(BaseModel):
    """What the store keeps per incident. `state` is None until the investigation finishes."""

    id: str
    run_status: RunStatus = "running"
    created_at: float = Field(default_factory=now)
    updated_at: float = Field(default_factory=now)
    state: IncidentState | None = None
    approval: Approval | None = None
    audit: list[AuditEvent] = Field(default_factory=list)
    error: str | None = None


class IncidentSummary(BaseModel):
    id: str
    run_status: RunStatus
    status: str | None  # the agents' status (diagnosed, needs_approval, pr_opened, ...)
    title: str | None
    service: str | None
    fix_kind: str | None
    awaiting_approval: bool
    decision: Decision | None
    created_at: float
    updated_at: float
