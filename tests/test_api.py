"""Control-plane API: reads, auth, starting runs, and the approve/reject flow."""

from __future__ import annotations

import os
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agents.state import (
    Alert,
    Diagnosis,
    FixPlan,
    FixResult,
    IncidentState,
    Review,
    TestRun,
)
from api.actions import NotApprovable, plan_action
from api.app import create_app
from api.models import IncidentRow
from api.store import InMemoryIncidentStore, PgIncidentStore
from tests.agents_fakes import AS_OF

TOKEN = "s3cret-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
SERVICES = ["orders", "payments", "inventory"]
WHO = {"reviewer": "zain", "comment": "looks right"}


def make_state(
    kind: str = "rollback",
    status: str = "needs_approval",
    *,
    commits: bool = True,
    service: str = "inventory",
    postmortem: str | None = "# Postmortem",
) -> IncidentState:
    return IncidentState(
        alert=Alert(id="inc-1", title="HighErrorRate", fired_at=AS_OF, as_of=AS_OF),
        status=status,  # type: ignore[arg-type]
        diagnosis=Diagnosis(
            root_cause_service=service,
            summary="bad commit",
            mechanism="divides by zero",
            evidence=["[t1]"],
            fix_class=kind,  # type: ignore[arg-type]
            confidence=0.9,
        ),
        fix=FixResult(
            plan=FixPlan(kind=kind, service=service, description=f"{kind} it"),  # type: ignore[arg-type]
            workspace="/tmp/ws" if commits else None,
            base_sha="a" if commits else None,
            head_sha="b" if commits else None,
            tests=TestRun(ran=True, passed=True),
        ),
        review=Review(verdict="escalate", reasons=["big diff"]),
        postmortem=postmortem,
    )


class FakeExecutor:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[str, str]] = []
        self.fail = fail

    def publish_pr(self, state: IncidentState) -> str:
        self.calls.append(("publish_pr", state.alert.id))
        if self.fail:
            raise RuntimeError("github is down")
        return "https://github.com/acme/shoplite/pull/9"

    def restart(self, service: str) -> str:
        self.calls.append(("restart", service))
        return f"restarted {service}"


class Env:
    def __init__(self, state: IncidentState | None = None, token: str | None = TOKEN) -> None:
        self.store = InMemoryIncidentStore()
        self.executor = FakeExecutor()
        self.started: list[Alert] = []
        self.state = state or make_state()

        def investigate(alert: Alert) -> IncidentState:
            self.started.append(alert)
            return self.state.model_copy(update={"alert": alert})

        self.app = create_app(
            self.store,
            investigate,
            self.executor,
            SERVICES,
            token=token,
            default_alert=lambda: Alert(
                id="inc-from-prom", title="Prometheus alerts firing", fired_at=1.0, as_of=1.0
            ),
        )
        self.client = TestClient(self.app)

    def seed(self, state: IncidentState | None = None, incident_id: str = "inc-1") -> None:
        self.store.save(IncidentRow(id=incident_id, run_status="done", state=state or self.state))


# ------------------------------------------------------------------------------------- reads


def test_health_and_metrics_are_open() -> None:
    env = Env()
    h = env.client.get("/health").json()
    assert h["status"] == "ok" and h["writes_enabled"] is True
    env.client.get("/incidents")
    text = env.client.get("/metrics").text
    assert 'api_requests_total{method="GET",route="/incidents",status="200"}' in text


def test_list_and_get_incident_with_summary_fields() -> None:
    env = Env()
    env.seed()
    [s] = env.client.get("/incidents").json()
    assert s["id"] == "inc-1" and s["awaiting_approval"] is True and s["fix_kind"] == "rollback"
    assert s["service"] == "inventory" and s["decision"] is None
    full = env.client.get("/incidents/inc-1").json()
    assert full["state"]["diagnosis"]["root_cause_service"] == "inventory"
    assert env.client.get("/incidents/nope").status_code == 404
    assert env.client.get("/incidents/bad%20id%3B").status_code == 404


def test_postmortem_endpoint_serves_markdown_or_404() -> None:
    env = Env()
    env.seed()
    r = env.client.get("/incidents/inc-1/postmortem")
    assert r.status_code == 200 and r.text == "# Postmortem"
    env.seed(make_state(postmortem=None), "inc-2")
    assert env.client.get("/incidents/inc-2/postmortem").status_code == 404


# -------------------------------------------------------------------------------------- auth


def test_changes_need_the_bearer_token() -> None:
    env = Env()
    env.seed()
    for path in ("/incidents/inc-1/approve", "/incidents/inc-1/reject"):
        assert env.client.post(path, json=WHO).status_code == 401
        assert (
            env.client.post(path, json=WHO, headers={"Authorization": "Bearer x"}).status_code
            == 401
        )
    assert env.client.post("/incidents", json={"title": "x"}).status_code == 401
    assert env.executor.calls == []


def test_without_a_configured_token_the_api_is_read_only() -> None:
    env = Env(token=None)
    env.seed()
    assert env.client.get("/health").json()["writes_enabled"] is False
    r = env.client.post("/incidents/inc-1/approve", json=WHO, headers=AUTH)
    assert r.status_code == 403 and env.executor.calls == []


# ------------------------------------------------------------------------------------ start


def test_start_runs_the_investigation_and_stores_the_result() -> None:
    env = Env(make_state(status="diagnosed"))
    r = env.client.post(
        "/incidents",
        json={"title": "HighErrorRate", "description": "orders 5xx"},
        headers=AUTH,
    )
    assert r.status_code == 202
    incident_id = r.json()["id"]
    assert env.started[0].title == "HighErrorRate"
    row = env.client.get(f"/incidents/{incident_id}").json()
    assert row["run_status"] == "done" and row["state"]["status"] == "diagnosed"
    assert [a["action"] for a in row["audit"]] == [
        "investigation queued",
        "investigation started",
        "investigation done",
    ]


def test_start_without_a_title_builds_the_alert_from_prometheus() -> None:
    env = Env(make_state(status="diagnosed"))
    r = env.client.post("/incidents", json={}, headers=AUTH)
    assert r.status_code == 202 and r.json()["id"] == "inc-from-prom"
    assert env.client.post("/incidents", json={}, headers=AUTH).status_code == 409  # same id


def test_a_crashed_investigation_is_recorded_as_failed() -> None:
    env = Env()

    def boom(alert: Alert) -> IncidentState:
        raise RuntimeError("loki unreachable")

    app = create_app(env.store, boom, env.executor, SERVICES, token=TOKEN)
    client = TestClient(app)
    r = client.post("/incidents", json={"title": "x"}, headers=AUTH)
    row = client.get(f"/incidents/{r.json()['id']}").json()
    assert row["run_status"] == "failed" and "loki unreachable" in row["error"]


def test_only_one_investigation_runs_at_a_time() -> None:
    """With no waiting room (max_queue=0) a second start is refused; the queue itself is tested
    in test_api_scale.py."""
    env = Env()
    nested: list[int] = []
    holder: dict[str, TestClient] = {}

    def investigate(alert: Alert) -> IncidentState:
        # a second start while this run is still going must be refused
        nested.append(
            holder["c"].post("/incidents", json={"title": "again"}, headers=AUTH).status_code
        )
        return env.state

    app = create_app(env.store, investigate, env.executor, SERVICES, token=TOKEN, max_queue=0)
    holder["c"] = TestClient(app)
    assert holder["c"].post("/incidents", json={"title": "first"}, headers=AUTH).status_code == 202
    assert nested == [429]
    # and the slot is free again once the run has finished
    nested.clear()
    assert holder["c"].post("/incidents", json={"title": "next"}, headers=AUTH).status_code in (
        202,
        409,
    )


# ----------------------------------------------------------------------------------- approve


def test_approving_a_code_fix_publishes_the_pull_request() -> None:
    env = Env()
    env.seed()
    r = env.client.post("/incidents/inc-1/approve", json=WHO, headers=AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert env.executor.calls == [("publish_pr", "inc-1")]
    assert body["approval"]["action"] == "publish_pr" and body["approval"]["ok"] is True
    assert body["approval"]["outcome"].endswith("/pull/9")
    assert body["state"]["status"] == "pr_opened" and body["state"]["pr"]["opened"] is True
    assert body["audit"][0]["action"] == "approved"
    assert body["audit"][0]["actor"] == "zain"


def test_a_decision_is_final_and_never_executes_twice() -> None:
    env = Env()
    env.seed()
    assert env.client.post("/incidents/inc-1/approve", json=WHO, headers=AUTH).status_code == 200
    assert env.client.post("/incidents/inc-1/approve", json=WHO, headers=AUTH).status_code == 409
    assert env.client.post("/incidents/inc-1/reject", json=WHO, headers=AUTH).status_code == 409
    assert len(env.executor.calls) == 1


def test_a_failed_action_is_reported_and_can_be_retried() -> None:
    env = Env()
    env.executor.fail = True
    env.seed()
    body = env.client.post("/incidents/inc-1/approve", json=WHO, headers=AUTH).json()
    assert body["approval"]["ok"] is False and "github is down" in body["approval"]["outcome"]
    assert body["state"]["status"] == "needs_approval"  # nothing was published
    env.executor.fail = False
    again = env.client.post("/incidents/inc-1/approve", json=WHO, headers=AUTH)
    assert again.status_code == 200 and again.json()["approval"]["ok"] is True


def test_approving_a_restart_restarts_only_the_planned_service() -> None:
    env = Env(make_state("restart", service="payments"))
    env.seed()
    body = env.client.post("/incidents/inc-1/approve", json=WHO, headers=AUTH).json()
    assert (
        env.executor.calls == [("restart", "payments")] and body["approval"]["action"] == "restart"
    )


def test_config_changes_are_recorded_for_a_human_not_executed() -> None:
    env = Env(make_state("config_change", service="payments"))
    env.seed()
    body = env.client.post("/incidents/inc-1/approve", json=WHO, headers=AUTH).json()
    assert env.executor.calls == []
    assert (
        body["approval"]["action"] == "manual"
        and "for a human to apply" in body["approval"]["outcome"]
    )


def test_unapprovable_incidents_are_refused() -> None:
    env = Env()
    env.seed(make_state(status="diagnosed"), "inc-a")  # nothing proposed
    env.seed(make_state(commits=False), "inc-b")  # no commits to publish
    env.store.save(IncidentRow(id="inc-c"))  # still running
    for incident_id in ("inc-a", "inc-b", "inc-c"):
        r = env.client.post(f"/incidents/{incident_id}/approve", json=WHO, headers=AUTH)
        assert r.status_code == 409, incident_id
    assert env.executor.calls == []


def test_unknown_service_restart_is_not_approvable() -> None:
    with pytest.raises(NotApprovable):
        plan_action(make_state("restart", service="kafka"), SERVICES)


# ------------------------------------------------------------------------------------ reject


def test_rejecting_records_who_and_why_and_executes_nothing() -> None:
    env = Env()
    env.seed()
    body = env.client.post(
        "/incidents/inc-1/reject", json={"reviewer": "zain", "comment": "too risky"}, headers=AUTH
    ).json()
    assert body["approval"]["decision"] == "rejected" and body["approval"]["comment"] == "too risky"
    assert env.executor.calls == []
    [s] = env.client.get("/incidents").json()
    assert s["awaiting_approval"] is False and s["decision"] == "rejected"


def test_decision_request_is_validated() -> None:
    env = Env()
    env.seed()
    r = env.client.post("/incidents/inc-1/approve", json={"reviewer": ""}, headers=AUTH)
    assert r.status_code == 422


# ---------------------------------------------------------------------------- postgres store


def pg_dsn() -> str | None:
    dsn = "postgresql://{u}:{p}@localhost:{port}/{d}".format(
        u=os.environ.get("POSTGRES_USER", "autosre"),
        p=os.environ.get("POSTGRES_PASSWORD", "autosre"),
        port=os.environ.get("POSTGRES_PORT", "5432"),
        d=os.environ.get("POSTGRES_DB", "autosre"),
    )
    try:
        PgIncidentStore(dsn, "incidents_test")
    except Exception:
        return None
    return dsn


def test_pg_store_round_trips_the_whole_record() -> None:
    dsn = pg_dsn()
    if dsn is None:
        pytest.skip("no Postgres on localhost (make up)")
    s = PgIncidentStore(dsn, "incidents_test")
    row: Any = IncidentRow(id="pg-1", run_status="done", state=make_state())
    s.save(row)
    row.updated_at += 5
    s.save(row)  # upsert
    got = s.get("pg-1")
    assert got is not None and got.state is not None and got.state.diagnosis is not None
    assert got.state.fix is not None and got.state.fix.plan.kind == "rollback"
    assert s.list()[0].id == "pg-1"
    assert s.get("missing") is None
    with pytest.raises(ValueError):
        PgIncidentStore(dsn, "x; drop table y")
