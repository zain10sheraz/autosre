"""Control-plane API: start investigations, read incidents, approve or reject proposed fixes.

Read endpoints are open (the console and Grafana use them); everything that changes anything
(start, approve, reject) needs `Authorization: Bearer <AUTOSRE_API_TOKEN>`. With no token
configured the API is read-only, so a forgotten setting fails closed.
"""

from __future__ import annotations

import inspect
import json
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Annotated

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
)

from agents.state import Alert, IncidentState, PullRequest
from api.actions import APPROVABLE, Executor, NotApprovable, plan_action
from api.auth import LoginConfig
from api.demo import DemoControl
from api.models import (
    Approval,
    AuditEvent,
    DecisionRequest,
    IncidentRow,
    IncidentSummary,
    StartRequest,
    now,
)
from api.store import IncidentStore

log = logging.getLogger("autosre.api")
ID = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
Investigator = Callable[..., IncidentState]  # (alert) or (alert, on_state)
ROOT = Path(__file__).resolve().parents[1]


def summarize(row: IncidentRow) -> IncidentSummary:
    s = row.state
    waiting = bool(s and s.status in APPROVABLE and s.fix is not None and not _decided(row))
    return IncidentSummary(
        id=row.id,
        run_status=row.run_status,
        status=s.status if s else None,
        title=s.alert.title if s else None,
        service=s.diagnosis.root_cause_service if s and s.diagnosis else None,
        fix_kind=s.fix.plan.kind if s and s.fix else None,
        awaiting_approval=waiting,
        decision=row.approval.decision if row.approval else None,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _decided(row: IncidentRow) -> bool:
    """A decision is final, except an approved action that failed (it may be retried)."""
    a = row.approval
    return a is not None and (a.decision == "rejected" or a.ok)


def create_app(
    store: IncidentStore,
    investigate: Investigator,
    executor: Executor,
    services: list[str],
    *,
    token: str | None,
    default_alert: Callable[[], Alert] | None = None,
    cors_origins: list[str] | None = None,
    results_dir: Path | None = None,
    demo: DemoControl | None = None,
    login: LoginConfig | None = None,
) -> FastAPI:
    app = FastAPI(title="AutoSRE control plane", version="0.1.0")
    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization", "Content-Type"],
        )
    bench_dir = results_dir or ROOT / "bench" / "results"
    wants_progress = len(inspect.signature(investigate).parameters) >= 2
    registry = CollectorRegistry()
    requests_total = Counter(
        "api_requests_total", "HTTP requests", ["method", "route", "status"], registry=registry
    )
    duration = Histogram(
        "api_request_duration_seconds", "HTTP latency", ["route"], registry=registry
    )
    incidents_total = Counter(
        "autosre_incidents_total", "Finished investigations", ["status"], registry=registry
    )
    approvals_total = Counter(
        "autosre_approvals_total", "Human decisions", ["decision", "action"], registry=registry
    )
    decision_lock = threading.Lock()  # one decision at a time: no double execution
    running = threading.Semaphore(1)  # one investigation at a time (free-tier LLM, 8 GB laptop)

    @app.middleware("http")
    async def red_metrics(request: Request, call_next: Callable) -> Response:  # type: ignore[type-arg]
        start = time.perf_counter()
        status = 500
        try:
            response: Response = await call_next(request)
            status = response.status_code
            return response
        finally:
            route = getattr(request.scope.get("route"), "path", "unmatched")
            requests_total.labels(request.method, route, str(status)).inc()
            duration.labels(route).observe(time.perf_counter() - start)

    def caller(authorization: str | None, query_token: str | None = None) -> str | None:
        """Who is calling: the signed-in email, 'api-token' for the static token, or None."""
        supplied = (authorization or "").removeprefix("Bearer ").strip() or (query_token or "")
        if not supplied:
            return None
        if token and secrets.compare_digest(supplied.encode(), token.encode()):
            return "api-token"
        return login.verify(supplied) if login else None

    def require_token(authorization: Annotated[str | None, Header()] = None) -> None:
        if not token and not login:
            raise HTTPException(403, "read-only: set AUTOSRE_API_TOKEN to enable changes")
        if caller(authorization) is None:
            raise HTTPException(401, "sign in, or send the bearer token")

    def require_read(
        authorization: Annotated[str | None, Header()] = None,
        token_q: str | None = Query(None, alias="token"),
    ) -> None:
        """With a login configured, reads need a session too (EventSource can only use ?token=)."""
        if login is not None and caller(authorization, token_q) is None:
            raise HTTPException(401, "sign in required")

    Auth = Depends(require_token)
    Reads = Depends(require_read)

    def load(incident_id: str) -> IncidentRow:
        if not ID.match(incident_id):
            raise HTTPException(404, "no such incident")
        row = store.get(incident_id)
        if row is None:
            raise HTTPException(404, "no such incident")
        return row

    def run_investigation(alert: Alert) -> None:
        row = IncidentRow(id=alert.id)

        def progress(state: IncidentState) -> None:  # the live trace: save after every node
            current = store.get(alert.id) or IncidentRow(id=alert.id)
            current.state, current.updated_at = state, now()
            store.save(current)

        try:
            row.state = investigate(alert, progress) if wants_progress else investigate(alert)
            row.run_status = "done"
            incidents_total.labels(row.state.status).inc()
        except Exception as exc:  # a crashed run must be visible, not silently "running"
            log.exception("investigation %s crashed", alert.id)
            row.run_status, row.error = "failed", f"{type(exc).__name__}: {str(exc)[:300]}"
            incidents_total.labels("crashed").inc()
        finally:
            running.release()
        row.updated_at = now()
        existing = store.get(alert.id)
        row.created_at = existing.created_at if existing else row.created_at
        row.audit = existing.audit if existing else []
        row.audit.append(AuditEvent(actor="autosre", action=f"investigation {row.run_status}"))
        store.save(row)

    # ----------------------------------------------------------------------------- read

    @app.get("/health")
    def health() -> dict[str, object]:
        return {
            "status": "ok",
            "writes_enabled": bool(token),
            "store": type(store).__name__,
        }

    @app.get("/metrics")
    def metrics() -> Response:
        return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)

    @app.get("/incidents", response_model=list[IncidentSummary], dependencies=[Reads])
    def list_incidents(limit: int = 50) -> list[IncidentSummary]:
        return [summarize(r) for r in store.list(max(1, min(limit, 200)))]

    @app.get("/incidents/{incident_id}", response_model=IncidentRow, dependencies=[Reads])
    def get_incident(incident_id: str) -> IncidentRow:
        return load(incident_id)

    @app.get(
        "/incidents/{incident_id}/postmortem",
        response_class=PlainTextResponse,
        dependencies=[Reads],
    )
    def get_postmortem(incident_id: str) -> str:
        row = load(incident_id)
        if not (row.state and row.state.postmortem):
            raise HTTPException(404, "no postmortem yet")
        return row.state.postmortem

    @app.get("/incidents/{incident_id}/events", dependencies=[Reads])
    def incident_events(incident_id: str) -> StreamingResponse:
        """Server-sent events: every new trace event of a running investigation, then `done`."""
        load(incident_id)

        def stream() -> Iterator[str]:
            sent, deadline = 0, time.time() + 1800
            while time.time() < deadline:
                row = store.get(incident_id)
                if row is None:
                    return
                trace = row.state.trace if row.state else []
                for i, ev in enumerate(trace[sent:], start=sent):
                    yield f"id: {i}\nevent: trace\ndata: {ev.model_dump_json()}\n\n"
                sent = len(trace)
                if row.state:
                    snap = {"status": row.state.status, "steps": row.state.steps}
                    yield f"event: status\ndata: {json.dumps(snap)}\n\n"
                if row.run_status != "running":
                    yield f"event: done\ndata: {json.dumps({'run_status': row.run_status})}\n\n"
                    return
                time.sleep(1.0)

        headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)

    @app.get("/benchmark", dependencies=[Reads])
    def benchmark() -> dict[str, object]:
        """The latest AutoSRE-Bench report (written by `make bench`)."""
        md, js = bench_dir / "latest.md", bench_dir / "latest.json"
        if not md.exists():
            raise HTTPException(404, "no benchmark results yet: run `make bench`")
        summary = json.loads(js.read_text()).get("summary", {}) if js.exists() else {}
        return {"markdown": md.read_text(encoding="utf-8"), "summary": summary}

    @app.post("/auth/login")
    def sign_in(body: dict[str, str]) -> dict[str, object]:
        if login is None:
            raise HTTPException(404, "sign-in is not configured (AUTOSRE_ADMIN_EMAIL/PASSWORD)")
        email = str(body.get("email", ""))
        if not login.check(email, str(body.get("password", ""))):
            time.sleep(0.5)  # slows down password guessing
            raise HTTPException(401, "wrong email or password")
        return {
            "token": login.issue(login.email),
            "email": login.email,
            "expires_in": login.ttl_seconds,
        }

    @app.get("/auth/me")
    def me(authorization: Annotated[str | None, Header()] = None) -> dict[str, object]:
        who = caller(authorization)
        if who is None:
            raise HTTPException(401, "not signed in")
        return {"email": who, "writes_enabled": True}

    @app.get("/demo", dependencies=[Reads])
    def demo_info() -> dict[str, object]:
        return {"enabled": demo is not None, "types": demo.types() if demo else []}

    # ---------------------------------------------------------------------------- change

    @app.post("/demo/inject", dependencies=[Auth])
    def demo_inject(body: dict[str, str]) -> dict[str, str]:
        if demo is None:
            raise HTTPException(404, "demo controls are off (set AUTOSRE_DEMO=1)")
        try:
            return {"message": demo.inject(str(body.get("type", "")))}
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/demo/revert", dependencies=[Auth])
    def demo_revert() -> dict[str, str]:
        if demo is None:
            raise HTTPException(404, "demo controls are off (set AUTOSRE_DEMO=1)")
        return {"message": demo.revert()}

    @app.post("/incidents", status_code=202, response_model=IncidentSummary, dependencies=[Auth])
    def start(body: StartRequest, tasks: BackgroundTasks) -> IncidentSummary:
        if body.title:
            t = now()
            alert = Alert(
                id=f"inc-{int(t)}",
                title=body.title,
                description=body.description,
                service=body.service,
                fired_at=t,
                as_of=t,
            )
        elif default_alert is not None:
            alert = default_alert()
        else:
            raise HTTPException(422, "give a title, or configure Prometheus-based alerts")
        if not running.acquire(blocking=False):
            raise HTTPException(429, "an investigation is already running; try again when it ends")
        try:  # the slot is released by the run itself; any failure before it starts frees it here
            if store.get(alert.id):
                raise HTTPException(409, f"incident {alert.id} already exists")
            row = IncidentRow(
                id=alert.id, audit=[AuditEvent(actor="api", action="investigation started")]
            )
            store.save(row)
        except BaseException:
            running.release()
            raise
        tasks.add_task(run_investigation, alert)
        return summarize(row)

    @app.post("/incidents/{incident_id}/approve", response_model=IncidentRow, dependencies=[Auth])
    def approve(incident_id: str, body: DecisionRequest) -> IncidentRow:
        with decision_lock:
            row = load(incident_id)
            if _decided(row):
                raise HTTPException(409, "this incident already has a decision")
            if row.state is None:
                raise HTTPException(409, "the investigation has not finished")
            try:
                plan = plan_action(row.state, services)
            except NotApprovable as exc:
                raise HTTPException(409, str(exc)) from exc
            row.audit.append(
                AuditEvent(actor=body.reviewer, action="approved", detail=body.comment[:300])
            )
            ok, outcome = True, ""
            try:
                if plan.kind == "publish_pr":
                    outcome = executor.publish_pr(row.state)
                    row.state.pr = PullRequest(opened=True, url=outcome)
                    row.state.status = "pr_opened"
                elif plan.kind == "restart":
                    assert row.state.fix is not None
                    outcome = executor.restart(row.state.fix.plan.service)
                else:
                    outcome = f"recorded for a human to apply: {plan.description}"
            except Exception as exc:
                ok, outcome = False, f"failed: {str(exc)[:300]}"
                log.warning("approved action failed for %s: %s", incident_id, outcome)
            row.approval = Approval(
                decision="approved",
                reviewer=body.reviewer,
                comment=body.comment,
                action=plan.kind,
                outcome=outcome,
                ok=ok,
            )
            row.audit.append(
                AuditEvent(
                    actor="autosre",
                    action=f"{plan.kind}: {'ok' if ok else 'failed'}",
                    detail=outcome,
                )
            )
            row.updated_at = now()
            store.save(row)
            approvals_total.labels("approved", plan.kind).inc()
            return row

    @app.post("/incidents/{incident_id}/reject", response_model=IncidentRow, dependencies=[Auth])
    def reject(incident_id: str, body: DecisionRequest) -> IncidentRow:
        with decision_lock:
            row = load(incident_id)
            if _decided(row):
                raise HTTPException(409, "this incident already has a decision")
            if row.state is None or row.state.status not in APPROVABLE:
                raise HTTPException(409, "nothing is waiting for a decision")
            row.approval = Approval(
                decision="rejected", reviewer=body.reviewer, comment=body.comment, ok=True
            )
            row.audit.append(
                AuditEvent(actor=body.reviewer, action="rejected", detail=body.comment[:300])
            )
            row.updated_at = now()
            store.save(row)
            approvals_total.labels("rejected", "none").inc()
            return row

    return app
