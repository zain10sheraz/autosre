"""What the console needs from the API: live trace (SSE), benchmark report, CORS, progress saves."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from agents.state import Alert, IncidentState, TraceEvent
from api.app import create_app
from api.models import IncidentRow
from api.store import InMemoryIncidentStore
from tests.agents_fakes import AS_OF
from tests.test_api import AUTH, SERVICES, TOKEN, FakeExecutor, make_state


def events(n: int) -> list[TraceEvent]:
    return [
        TraceEvent(kind="node", name=f"step{i}", started_at=float(i), duration_ms=5)
        for i in range(n)
    ]


def parse_sse(text: str) -> list[tuple[str, dict[str, object]]]:
    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(ln.split(": ", 1) for ln in block.splitlines() if ": " in ln)
        out.append((lines["event"], json.loads(lines["data"])))
    return out


def test_sse_streams_the_trace_then_done(tmp_path: Path) -> None:
    store = InMemoryIncidentStore()
    state = make_state().model_copy(update={"trace": events(3)})
    store.save(IncidentRow(id="inc-1", run_status="done", state=state))
    app = create_app(store, lambda a: state, FakeExecutor(), SERVICES, token=TOKEN)
    resp = TestClient(app).get("/incidents/inc-1/events")
    assert resp.headers["content-type"].startswith("text/event-stream")
    seen = parse_sse(resp.text)
    names = [d["name"] for kind, d in seen if kind == "trace"]
    assert names == ["step0", "step1", "step2"]
    assert seen[-1] == ("done", {"run_status": "done"})
    assert TestClient(app).get("/incidents/nope/events").status_code == 404


def test_progress_is_saved_while_the_investigation_runs() -> None:
    store = InMemoryIncidentStore()
    seen: list[int] = []

    def investigate(alert: Alert, on_state):  # type: ignore[no-untyped-def]
        for n in (1, 2):
            on_state(IncidentState(alert=alert, trace=events(n)))
            row = store.get(alert.id)
            assert row is not None and row.run_status == "running"
            seen.append(len(row.state.trace) if row.state else -1)
        return IncidentState(alert=alert, status="diagnosed", trace=events(2))

    app = create_app(store, investigate, FakeExecutor(), SERVICES, token=TOKEN)
    client = TestClient(app)
    r = client.post("/incidents", json={"title": "x"}, headers=AUTH)
    assert r.status_code == 202
    assert seen == [1, 2]  # partial states were visible mid-run
    final = store.get(r.json()["id"])
    assert final is not None and final.run_status == "done" and final.state
    assert final.state.status == "diagnosed"


def test_benchmark_endpoint(tmp_path: Path) -> None:
    store = InMemoryIncidentStore()
    app = create_app(
        store, lambda a: make_state(), FakeExecutor(), SERVICES, token=TOKEN, results_dir=tmp_path
    )
    client = TestClient(app)
    assert client.get("/benchmark").status_code == 404
    (tmp_path / "latest.md").write_text("# AutoSRE-Bench results\n", encoding="utf-8")
    (tmp_path / "latest.json").write_text(json.dumps({"summary": {"hybrid": {"runs": 3}}}))
    body = client.get("/benchmark").json()
    assert body["markdown"].startswith("# AutoSRE-Bench") and body["summary"]["hybrid"]["runs"] == 3


def test_cors_allows_only_the_console_origin() -> None:
    app = create_app(
        InMemoryIncidentStore(),
        lambda a: make_state(),
        FakeExecutor(),
        SERVICES,
        token=TOKEN,
        cors_origins=["http://localhost:3000"],
    )
    client = TestClient(app)
    ok = client.get("/health", headers={"Origin": "http://localhost:3000"})
    assert ok.headers["access-control-allow-origin"] == "http://localhost:3000"
    other = client.get("/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in other.headers
    assert AS_OF > 0


class FakeDemo:
    def __init__(self) -> None:
        self.active = False

    def types(self) -> list[str]:
        return ["buggy_commit", "memory_leak"]

    def inject(self, failure_type: str) -> str:
        if self.active:
            raise RuntimeError("a fault is already active")
        self.active = True
        return f"injected {failure_type}"

    def revert(self) -> str:
        self.active = False
        return "reverted"


def test_demo_controls_need_the_token_and_are_off_by_default() -> None:
    off = TestClient(
        create_app(
            InMemoryIncidentStore(), lambda a: make_state(), FakeExecutor(), SERVICES, token=TOKEN
        )
    )
    assert off.get("/demo").json() == {"enabled": False, "types": []}
    assert off.post("/demo/inject", json={"type": "x"}, headers=AUTH).status_code == 404
    on = TestClient(
        create_app(
            InMemoryIncidentStore(),
            lambda a: make_state(),
            FakeExecutor(),
            SERVICES,
            token=TOKEN,
            demo=FakeDemo(),
        )
    )
    assert on.get("/demo").json()["types"] == ["buggy_commit", "memory_leak"]
    assert on.post("/demo/inject", json={"type": "buggy_commit"}).status_code == 401
    assert on.post("/demo/inject", json={"type": "buggy_commit"}, headers=AUTH).json() == {
        "message": "injected buggy_commit"
    }
    assert on.post("/demo/inject", json={"type": "memory_leak"}, headers=AUTH).status_code == 409
    assert on.post("/demo/revert", headers=AUTH).json() == {"message": "reverted"}


# ------------------------------------------------------------------------------- sign-in

from api.auth import LoginConfig  # noqa: E402


def login_client(**kw: object) -> TestClient:
    cfg = LoginConfig("zain@example.com", "correct horse", secret=b"k" * 32, **kw)  # type: ignore[arg-type]
    store = InMemoryIncidentStore()
    store.save(IncidentRow(id="inc-1", run_status="done", state=make_state()))
    return TestClient(
        create_app(store, lambda a: make_state(), FakeExecutor(), SERVICES, token=None, login=cfg)
    )


def test_login_flow_protects_reads_and_writes() -> None:
    c = login_client()
    assert c.get("/health").status_code == 200  # health stays open for probes
    assert c.get("/incidents").status_code == 401
    assert c.post("/incidents", json={"title": "x"}).status_code == 401
    bad = c.post("/auth/login", json={"email": "zain@example.com", "password": "nope"})
    assert bad.status_code == 401
    assert (
        c.post(
            "/auth/login", json={"email": "other@x.com", "password": "correct horse"}
        ).status_code
        == 401
    )
    ok = c.post("/auth/login", json={"email": "ZAIN@example.com", "password": "correct horse"})
    assert ok.status_code == 200
    h = {"Authorization": f"Bearer {ok.json()['token']}"}
    assert c.get("/incidents", headers=h).status_code == 200
    assert c.get("/auth/me", headers=h).json()["email"] == "zain@example.com"
    assert c.get("/auth/me").status_code == 401


def test_session_token_works_for_sse_query_param_but_not_tampered_or_expired() -> None:
    cfg = LoginConfig("a@b.c", "pw", secret=b"s" * 32, ttl_seconds=60)
    tok = cfg.issue("a@b.c", now=1000.0)
    assert cfg.verify(tok, now=1010.0) == "a@b.c"
    assert cfg.verify(tok, now=1061.0) is None  # expired
    assert cfg.verify(tok[:-2] + "00", now=1010.0) is None  # tampered signature
    assert cfg.verify("garbage", now=1010.0) is None
    other = LoginConfig("a@b.c", "pw", secret=b"t" * 32)
    assert other.verify(tok, now=1010.0) is None  # signed with a different secret
    c = login_client()
    good = c.post(
        "/auth/login", json={"email": "zain@example.com", "password": "correct horse"}
    ).json()["token"]
    assert c.get("/incidents/inc-1/events").status_code == 401
    assert c.get(f"/incidents/inc-1/events?token={good}").status_code == 200
