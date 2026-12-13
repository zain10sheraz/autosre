"""Control-plane API: start investigations, read incidents, approve or reject proposed fixes.

Read endpoints are open (the console and Grafana use them); everything that changes anything
(start, approve, reject) needs `Authorization: Bearer <AUTOSRE_API_TOKEN>`. With no token
configured the API is read-only, so a forgotten setting fails closed.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
import secrets
import threading
import time
from collections import Counter as Tally
from collections.abc import AsyncIterator, Callable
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
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from starlette.background import BackgroundTask

from agents.state import Alert, IncidentState, PullRequest
from api.actions import APPROVABLE, Executor, NotApprovable, plan_action
from api.auth import LoginConfig
from api.demo import DemoControl
from api.limits import RateLimiter, Slots, TTLCache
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


def compute_stats(rows: list[IncidentRow], active: int, streams: Slots) -> dict[str, object]:
    """Aggregate numbers for the overview charts (counts, medians, a 14-day histogram)."""
    import statistics
    from datetime import UTC, datetime, timedelta

    by_status: Tally[str] = Tally()
    by_service: Tally[str] = Tally()
    by_severity: Tally[str] = Tally()
    by_fix: Tally[str] = Tally()
    approvals: Tally[str] = Tally()
    durations: list[float] = []
    tokens, cost, prs = 0, 0.0, 0
    for r in rows:
        s = r.state
        by_status[(s.status if s else r.run_status)] += 1
        if s and s.diagnosis:
            by_service[s.diagnosis.root_cause_service] += 1
        if s and s.triage:
            by_severity[s.triage.severity] += 1
        if s and s.fix:
            by_fix[s.fix.plan.kind] += 1
        if s:
            tokens += s.usage.prompt_tokens + s.usage.completion_tokens
            cost += s.usage.cost_usd
            prs += 1 if s.pr and s.pr.opened else 0
        if r.approval:
            approvals[r.approval.decision] += 1
        if r.run_status == "done" and r.updated_at >= r.created_at:
            durations.append(r.updated_at - r.created_at)
    today = datetime.now(UTC).date()
    days = [today - timedelta(days=i) for i in range(13, -1, -1)]
    per_day: Tally[str] = Tally(
        datetime.fromtimestamp(r.created_at, UTC).date().isoformat() for r in rows
    )
    return {
        "total": len(rows),
        "by_status": dict(by_status),
        "by_service": dict(by_service),
        "by_severity": dict(by_severity),
        "by_fix_kind": dict(by_fix),
        "approvals": dict(approvals),
        "prs_opened": prs,
        "median_run_seconds": round(statistics.median(durations), 1) if durations else None,
        "tokens": tokens,
        "cost_usd": round(cost, 4),
        "per_day": [{"date": d.isoformat(), "count": per_day.get(d.isoformat(), 0)} for d in days],
        "load": {"active": active, "streams": streams.in_use, "stream_capacity": streams.size},
    }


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
    rate_per_minute: int = 300,
    login_per_minute: int = 8,
    write_per_minute: int = 30,
    max_streams: int = 40,
    max_queue: int = 5,
    trust_proxy: bool = False,
) -> FastAPI:
    app = FastAPI(title="AutoSRE control plane", version="0.1.0")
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
    queue_depth = Gauge(
        "autosre_queue_depth", "Investigations running or waiting", registry=registry
    )
    streams_open = Gauge("autosre_streams_open", "Open live-trace streams", registry=registry)
    limited_total = Counter(
        "api_rate_limited_total", "Requests refused by a limit", ["limit"], registry=registry
    )
    decision_lock = threading.Lock()  # one decision at a time: no double execution
    # One investigation runs at a time (free-tier LLM, small machine); up to `max_queue` more wait
    # their turn as "queued" instead of being turned away.
    running = threading.Semaphore(1)
    in_flight = Slots(max_queue + 1)
    streams = Slots(max_streams)
    ip_limit = RateLimiter(rate_per_minute)
    write_limit = RateLimiter(write_per_minute)
    login_limit = RateLimiter(login_per_minute)
    rows_cache: TTLCache[list[IncidentRow]] = TTLCache(2.0)  # a burst of readers shares one query
    stats_cache: TTLCache[dict[str, object]] = TTLCache(5.0)
    bench_cache: dict[tuple[int, int], dict[str, object]] = {}

    def client_ip(request: Request) -> str:
        if trust_proxy:  # only behind a proxy you control: otherwise the header is forgeable
            fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            if fwd:
                return fwd
        return request.client.host if request.client else "unknown"

    @app.middleware("http")
    async def limits(request: Request, call_next: Callable) -> Response:  # type: ignore[type-arg]
        path = request.url.path
        if path in ("/health", "/metrics") or request.method == "OPTIONS":
            passthrough: Response = await call_next(request)  # never throttle probes or preflights
            return passthrough
        ip = client_ip(request)
        checks: list[tuple[str, RateLimiter, str]] = [("ip", ip_limit, ip)]
        if path == "/auth/login":
            checks.append(("login", login_limit, ip))
        elif request.method == "POST":
            checks.append(("write", write_limit, ip))
        for name, limiter, key in checks:
            wait = limiter.hit(key)
            if wait:
                limited_total.labels(name).inc()
                return JSONResponse(
                    {"detail": f"too many requests: try again in {int(wait) + 1} s"},
                    status_code=429,
                    headers={"Retry-After": str(int(wait) + 1)},
                )
        response: Response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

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

    if cors_origins:  # added last = outermost, so even a 429 carries the CORS headers
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization", "Content-Type"],
        )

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
        who = caller(authorization)
        if who is None:
            raise HTTPException(401, "sign in, or send the bearer token")
        if login is not None and login.role(who) == "guest":
            raise HTTPException(
                403, "guest accounts are read-only: sign in as admin to change things"
            )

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

    def mark_running(incident_id: str) -> None:
        current = store.get(incident_id)
        if current is not None and current.run_status == "queued":
            current.run_status, current.updated_at = "running", now()
            current.audit.append(AuditEvent(actor="autosre", action="investigation started"))
            store.save(current)
            rows_cache.clear()

    def run_investigation(alert: Alert) -> None:
        """Wait for the single investigation slot, run, then free the queue place."""
        queue_depth.inc()
        try:
            with running:
                mark_running(alert.id)
                _investigate(alert)
        finally:
            queue_depth.dec()
            in_flight.give()
            rows_cache.clear()

    def _investigate(alert: Alert) -> None:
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

    def all_rows() -> list[IncidentRow]:
        return rows_cache.get(lambda: store.list(200))

    @app.get("/incidents", response_model=list[IncidentSummary], dependencies=[Reads])
    def list_incidents(limit: int = Query(50, ge=1, le=200)) -> list[IncidentSummary]:
        return [summarize(r) for r in all_rows()[:limit]]

    @app.get("/stats", dependencies=[Reads])
    def stats() -> dict[str, object]:
        """Numbers for the console's overview charts, computed from the latest 200 incidents."""
        return stats_cache.get(lambda: compute_stats(all_rows(), in_flight.in_use, streams))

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
    async def incident_events(incident_id: str) -> StreamingResponse:
        """Server-sent events: every new trace event of a running investigation, then `done`.

        Async on purpose: a waiting stream costs no thread, so many viewers cannot starve the
        API. The number of open streams is capped; the console falls back to polling on 429.
        """
        await run_in_threadpool(load, incident_id)
        if not streams.take():
            raise HTTPException(429, "too many people are watching live right now; retry shortly")
        streams_open.inc()
        released = threading.Event()

        def release() -> None:  # idempotent: the generator and the response both call it
            if not released.is_set():
                released.set()
                streams.give()
                streams_open.dec()

        async def stream() -> AsyncIterator[str]:
            sent, deadline, quiet = 0, time.time() + 1800, 0
            try:
                while time.time() < deadline:
                    row = await run_in_threadpool(store.get, incident_id)
                    if row is None:
                        return
                    trace = row.state.trace if row.state else []
                    fresh = trace[sent:]
                    for i, ev in enumerate(fresh, start=sent):
                        yield f"id: {i}\nevent: trace\ndata: {ev.model_dump_json()}\n\n"
                    sent = len(trace)
                    if row.state:
                        snap = {"status": row.state.status, "steps": row.state.steps}
                        yield f"event: status\ndata: {json.dumps(snap)}\n\n"
                    if row.run_status in ("done", "failed"):
                        yield f"event: done\ndata: {json.dumps({'run_status': row.run_status})}\n\n"
                        return
                    quiet = 0 if fresh else quiet + 1
                    if quiet and quiet % 15 == 0:
                        yield ": keep-alive\n\n"  # stops proxies closing an idle stream
                    await asyncio.sleep(1.0)
            finally:
                release()

        headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers=headers,
            background=BackgroundTask(release),
        )

    @app.get("/benchmark", dependencies=[Reads])
    def benchmark() -> dict[str, object]:
        """The latest AutoSRE-Bench report (written by `make bench`)."""
        md, js = bench_dir / "latest.md", bench_dir / "latest.json"
        if not md.exists():
            raise HTTPException(404, "no benchmark results yet: run `make bench`")
        key = (md.stat().st_mtime_ns, js.stat().st_mtime_ns if js.exists() else 0)
        hit = bench_cache.get(key)
        if hit is None:  # the report only changes when `make bench` runs: parse it once
            summary = (
                json.loads(js.read_text(encoding="utf-8")).get("summary", {}) if js.exists() else {}
            )
            hit = {"markdown": md.read_text(encoding="utf-8"), "summary": summary}
            bench_cache.clear()
            bench_cache[key] = hit
        return hit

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
            "role": "admin",
            "expires_in": login.ttl_seconds,
        }

    @app.get("/auth/options")
    def auth_options() -> dict[str, bool]:
        """What the sign-in page may offer (public: it is needed before anyone is signed in)."""
        return {"login": login is not None, "guests": bool(login and login.guests)}

    @app.post("/auth/guest")
    def guest_sign_in() -> dict[str, object]:
        """Read-only visitor session, so people can look around without the admin password."""
        if login is None or not login.guests:
            raise HTTPException(404, "guest access is off (set AUTOSRE_GUESTS=1)")
        return {
            "token": login.issue_guest(),
            "email": login.guest_email,
            "role": "guest",
            "expires_in": login.guest_ttl_seconds,
        }

    @app.get("/auth/me")
    def me(authorization: Annotated[str | None, Header()] = None) -> dict[str, object]:
        who = caller(authorization)
        if who is None:
            raise HTTPException(401, "not signed in")
        role = login.role(who) if login is not None else "admin"
        return {"email": who, "role": role, "writes_enabled": role == "admin"}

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
                id=f"inc-{int(t * 1000)}",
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
        if not in_flight.take():
            raise HTTPException(
                429, f"the queue is full ({max_queue} waiting); try again in a few minutes"
            )
        try:  # the place is freed by the run itself; any failure before it starts frees it here
            if store.get(alert.id):
                raise HTTPException(409, f"incident {alert.id} already exists")
            row = IncidentRow(
                id=alert.id,
                run_status="queued",
                audit=[AuditEvent(actor="api", action="investigation queued")],
            )
            store.save(row)
            rows_cache.clear()
        except BaseException:
            in_flight.give()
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
