"""Many users at once: rate limits, the investigation queue, stream cap, guests, stats."""

from __future__ import annotations

import threading
import time

from fastapi.testclient import TestClient

from agents.state import Alert, IncidentState
from api.app import create_app
from api.auth import LoginConfig
from api.limits import RateLimiter, Slots, TTLCache
from api.models import IncidentRow
from api.store import InMemoryIncidentStore
from tests.test_api import AUTH, SERVICES, TOKEN, FakeExecutor, make_state


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def test_rate_limiter_blocks_then_recovers() -> None:
    clock = Clock()
    rl = RateLimiter(3, window=60, clock=clock)
    assert [rl.hit("a") for _ in range(3)] == [0.0, 0.0, 0.0]
    wait = rl.hit("a")
    assert 0 < wait <= 60
    assert rl.hit("b") == 0.0  # another caller is unaffected
    clock.t += 61
    assert rl.hit("a") == 0.0


def test_rate_limiter_forgets_quiet_keys() -> None:
    clock = Clock()
    rl = RateLimiter(2, window=10, clock=clock)
    for i in range(50):
        rl.hit(f"ip{i}")
    clock.t += 30
    rl.hit("fresh")
    assert len(rl._hits) == 1  # memory cannot grow forever


def test_slots_and_cache() -> None:
    s = Slots(2)
    assert s.take() and s.take() and not s.take()
    s.give()
    assert s.take() and s.in_use == 2
    s.give()
    s.give()
    s.give()  # extra gives never exceed the size
    assert s.in_use == 0

    clock, calls = Clock(), []
    cache: TTLCache[int] = TTLCache(5, clock=clock)

    def compute() -> int:
        calls.append(1)
        return len(calls)

    assert cache.get(compute) == 1 and cache.get(compute) == 1
    clock.t += 6
    assert cache.get(compute) == 2


def make(store: InMemoryIncidentStore | None = None, investigate=None, **kw):  # type: ignore[no-untyped-def]
    store = store or InMemoryIncidentStore()
    fn = investigate or (lambda a: make_state())
    return store, create_app(store, fn, FakeExecutor(), SERVICES, token=TOKEN, **kw)


def test_ip_rate_limit_returns_429_with_retry_after_but_never_throttles_probes() -> None:
    _, app = make(rate_per_minute=3)
    c = TestClient(app)
    assert [c.get("/incidents").status_code for _ in range(3)] == [200, 200, 200]
    r = c.get("/incidents")
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    assert all(c.get("/health").status_code == 200 for _ in range(10))


def test_login_is_throttled_against_password_guessing() -> None:
    login = LoginConfig("a@b.dev", "right")
    _, app = make(login=login, login_per_minute=2)
    c = TestClient(app)
    bad = {"email": "a@b.dev", "password": "wrong"}
    codes = [c.post("/auth/login", json=bad).status_code for _ in range(3)]
    assert codes == [401, 401, 429]
    # the limit is per caller and keeps blocking even the right password for a while
    assert c.post("/auth/login", json={"email": "a@b.dev", "password": "right"}).status_code == 429


def test_writes_are_throttled_separately() -> None:
    _, app = make(write_per_minute=2, max_queue=10)
    c = TestClient(app)
    codes = [
        c.post("/incidents", json={"title": f"t{i}"}, headers=AUTH).status_code for i in range(3)
    ]
    assert codes[:2] == [202, 202] and codes[2] == 429


def wait_for(cond, timeout: float = 5.0) -> bool:  # type: ignore[no-untyped-def]
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_second_investigation_queues_and_a_full_queue_is_refused() -> None:
    release = threading.Event()

    def slow(alert: Alert) -> IncidentState:
        release.wait(10)
        return make_state()

    store, app = make(investigate=slow, max_queue=1, write_per_minute=100)
    client = TestClient(app)
    ids: list[str] = []

    def start(title: str) -> None:
        r = client.post("/incidents", json={"title": title}, headers=AUTH)
        ids.append(r.json()["id"])

    first = threading.Thread(target=start, args=("one",))
    first.start()
    assert wait_for(lambda: any(r.run_status == "running" for r in store.list()))
    second = threading.Thread(target=start, args=("two",))
    second.start()
    assert wait_for(lambda: any(r.run_status == "queued" for r in store.list()))

    refused = client.post("/incidents", json={"title": "three"}, headers=AUTH)
    assert refused.status_code == 429 and "queue is full" in refused.json()["detail"]
    assert len(store.list()) == 2  # the refused one left nothing behind

    release.set()
    first.join(10)
    second.join(10)
    assert sorted(r.run_status for r in store.list()) == ["done", "done"]
    # and the place is free again afterwards
    assert client.post("/incidents", json={"title": "four"}, headers=AUTH).status_code == 202


def test_incident_ids_do_not_collide_within_a_second() -> None:
    _, app = make(max_queue=10, write_per_minute=100)
    c = TestClient(app)
    ids = {
        c.post("/incidents", json={"title": f"t{i}"}, headers=AUTH).json()["id"] for i in range(5)
    }
    assert len(ids) == 5


def test_guest_can_read_but_never_change_anything() -> None:
    login = LoginConfig("admin@x.dev", "pw", guests=True)
    store, app = make(login=login)
    store.save(IncidentRow(id="inc-1", run_status="done", state=make_state()))
    c = TestClient(app)
    g = c.post("/auth/guest").json()
    assert g["role"] == "guest" and g["expires_in"] < login.ttl_seconds
    h = {"Authorization": f"Bearer {g['token']}"}
    assert c.get("/incidents", headers=h).status_code == 200
    assert c.get("/auth/me", headers=h).json()["role"] == "guest"
    assert c.post("/incidents", json={"title": "x"}, headers=h).status_code == 403
    assert c.post("/incidents/inc-1/approve", json={"reviewer": "g"}, headers=h).status_code == 403
    assert c.post("/demo/inject", json={"type": "memory_leak"}, headers=h).status_code == 403
    admin = c.post("/auth/login", json={"email": "admin@x.dev", "password": "pw"}).json()
    assert admin["role"] == "admin"
    ah = {"Authorization": f"Bearer {admin['token']}"}
    assert c.get("/auth/me", headers=ah).json()["writes_enabled"] is True


def test_guest_sign_in_is_off_unless_enabled() -> None:
    _, app = make(login=LoginConfig("admin@x.dev", "pw"))
    assert TestClient(app).post("/auth/guest").status_code == 404
    _, bare = make()
    assert TestClient(bare).post("/auth/guest").status_code == 404


def test_stats_endpoint_summarises_incidents() -> None:
    store, app = make()
    store.save(IncidentRow(id="inc-1", run_status="done", state=make_state()))
    store.save(IncidentRow(id="inc-2", run_status="queued"))
    body = TestClient(app).get("/stats").json()
    assert body["total"] == 2
    assert body["by_status"]["queued"] == 1
    assert len(body["per_day"]) == 14 and sum(d["count"] for d in body["per_day"]) == 2
    assert body["load"]["stream_capacity"] == 40


def test_list_limit_is_bounded() -> None:
    _, app = make()
    c = TestClient(app)
    assert c.get("/incidents?limit=0").status_code == 422
    assert c.get("/incidents?limit=5000").status_code == 422
    assert c.get("/incidents?limit=200").status_code == 200


def test_live_streams_are_capped() -> None:
    store, app = make(max_streams=0)
    store.save(IncidentRow(id="inc-1", run_status="done", state=make_state()))
    r = TestClient(app).get("/incidents/inc-1/events")
    assert r.status_code == 429


def test_stream_slot_is_returned_when_the_stream_ends() -> None:
    store, app = make(max_streams=1)
    store.save(IncidentRow(id="inc-1", run_status="done", state=make_state()))
    c = TestClient(app)
    assert c.get("/incidents/inc-1/events").status_code == 200
    assert c.get("/incidents/inc-1/events").status_code == 200  # the first one gave its slot back


def test_cors_headers_are_present_even_on_a_429() -> None:
    _, app = make(rate_per_minute=1, cors_origins=["http://localhost:3001"])
    c = TestClient(app)
    h = {"Origin": "http://localhost:3001"}
    c.get("/incidents", headers=h)
    r = c.get("/incidents", headers=h)
    assert r.status_code == 429
    assert r.headers.get("access-control-allow-origin") == "http://localhost:3001"


def test_auth_options_tell_the_login_page_what_to_offer() -> None:
    _, plain = make()
    assert TestClient(plain).get("/auth/options").json() == {"login": False, "guests": False}
    _, with_guests = make(login=LoginConfig("a@b.dev", "pw", guests=True))
    assert TestClient(with_guests).get("/auth/options").json() == {"login": True, "guests": True}
