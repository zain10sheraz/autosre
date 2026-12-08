"""Incident memory: embedder, stores, the Investigator hint, the search tool, and `remember`."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from agents.config import load_config
from agents.graph import run_incident
from agents.memory.embed import HashingEmbedder, cosine, tokenize
from agents.memory.store import (
    Hit,
    IncidentRecord,
    InMemoryStore,
    PastIncidents,
    PgVectorStore,
    vector_literal,
)
from agents.nodes.fix_nodes import remember
from agents.state import Alert, Diagnosis, FixPlan, FixResult, IncidentState, TestRun
from agents.tools.builtin import PastIncidentsArgs, search_past_incidents
from tests.agents_fakes import (
    AS_OF,
    FINAL,
    TRIAGE,
    ScriptedLLM,
    make_context,
    make_deps,
    tool_step,
)

ALERT = Alert(
    id="inc-9",
    title="DownstreamFailing",
    description="orders sees 5xx from inventory",
    fired_at=AS_OF - 60,
    as_of=AS_OF,
)
BUG = IncidentRecord(
    incident_id="inc-bug",
    service="inventory",
    fix_class="rollback",
    symptoms="HighErrorRate on inventory; DownstreamFailing on orders",
    root_cause="Commit 204dab0 added a bulk discount that divides by zero when quantity is 1.",
    mechanism="price_cents // (10 * (qty - 1)) raises ZeroDivisionError: reservations 5xx.",
    resolution="Revert 204dab0: feat(inventory): apply bulk discount to multi-unit lines",
)
LEAK = IncidentRecord(
    incident_id="inc-leak",
    service="inventory",
    fix_class="rollback",
    symptoms="Anomaly detected: abnormal memory growth, no alert rule fired",
    root_cause="Commit 2562170 appends every request to an unbounded in-memory audit trail.",
    mechanism="the audit_trail list grows forever, so resident memory climbs and latency rises",
    resolution="Revert 2562170: feat(inventory): keep a request audit trail",
)


def store() -> InMemoryStore:
    s = InMemoryStore(HashingEmbedder())
    s.add(BUG)
    s.add(LEAK)
    return s


# ----------------------------------------------------------------------------------- embedder


def test_embedding_is_deterministic_normalised_and_fixed_size() -> None:
    e = HashingEmbedder(64)
    a, b = e.embed("payments config rollout failed"), e.embed("payments config rollout failed")
    assert a == b and len(a) == 64 == e.dim
    assert sum(x * x for x in a) == pytest.approx(1.0)
    assert e.embed("") == [0.0] * 64  # nothing to embed is a zero vector, not a crash


def test_tokenizer_drops_commit_hashes_so_the_same_bug_matches_across_shas() -> None:
    a = tokenize("Commit 204dab0 divides by zero in bulk pricing")
    b = tokenize("Commit 61ac245 divides by zero in bulk pricing")
    assert a == b and not any("204dab0" in t for t in a)
    assert "config" in tokenize("config-738d56f rotated")  # config refs keep their meaning


def test_similar_text_scores_higher_than_unrelated_text() -> None:
    e = HashingEmbedder()
    q = e.embed("inventory commit divides by zero in bulk discount pricing, 5xx errors")
    assert cosine(q, e.embed(BUG.text())) > cosine(q, e.embed(LEAK.text())) + 0.2


# -------------------------------------------------------------------------------------- stores


def test_in_memory_store_ranks_filters_and_upserts() -> None:
    s = store()
    hits = s.search("division by zero bulk discount inventory 5xx", 5, 0.0)
    assert hits[0].record.incident_id == "inc-bug"
    assert s.search("division by zero bulk discount inventory 5xx", 5, 0.99) == []
    s.add(BUG.model_copy(update={"resolution": "changed"}))  # same id: replaced, not duplicated
    assert s.count() == 2
    s.clear()
    assert s.count() == 0


def test_only_verified_fixes_can_be_stored() -> None:
    with pytest.raises(ValueError):
        IncidentRecord(**{**BUG.model_dump(), "outcome": "guess"})


def test_vector_literal_format() -> None:
    assert vector_literal([0.5, -1.0]) == "[0.500000,-1.000000]"


class BrokenStore:
    def add(self, record: IncidentRecord) -> None:
        raise RuntimeError("db down")

    def search(self, query: str, top_k: int, min_similarity: float) -> list[Hit]:
        raise RuntimeError("db down")

    def count(self) -> int:
        return 0

    def clear(self) -> None:
        pass


def test_a_down_database_never_breaks_an_investigation() -> None:
    mem = PastIncidents(BrokenStore(), 0.4)
    assert mem.hits("anything", 3) == [] and mem.search("anything", 3) == []
    assert mem.remember(BUG) is False


def pg_dsn() -> str | None:
    """A reachable pgvector database, or None (tests are skipped without one)."""
    dsn = "postgresql://{u}:{p}@localhost:{port}/{d}".format(
        u=os.environ.get("POSTGRES_USER", "autosre"),
        p=os.environ.get("POSTGRES_PASSWORD", "autosre"),
        port=os.environ.get("POSTGRES_PORT", "5432"),
        d=os.environ.get("POSTGRES_DB", "autosre"),
    )
    try:
        PgVectorStore(dsn, HashingEmbedder(), "incident_memory_test").clear()
    except Exception:
        return None
    return dsn


def test_pgvector_store_round_trip() -> None:
    dsn = pg_dsn()
    if dsn is None:
        pytest.skip("no pgvector database on localhost (make up)")
    s = PgVectorStore(dsn, HashingEmbedder(), "incident_memory_test")
    s.clear()
    s.add(BUG)
    s.add(LEAK)
    s.add(BUG)  # upsert
    assert s.count() == 2
    top = s.search("division by zero bulk discount inventory 5xx", 2, 0.0)
    assert top[0].record == BUG and top[0].similarity > top[1].similarity
    s.clear()


def test_pgvector_rejects_unsafe_table_names() -> None:
    with pytest.raises(ValueError):
        PgVectorStore("postgresql://x", HashingEmbedder(), "t; drop table users")


# --------------------------------------------------------------------------- tool and prompt


def test_search_past_incidents_tool_prints_matches_or_says_none(tmp_path: Path) -> None:
    ctx = make_context(tmp_path, memory=PastIncidents(store(), 0.3))
    out = search_past_incidents(ctx, PastIncidentsArgs(query="bulk discount division by zero"))
    assert "204dab0" in out and "similarity" in out and "2562170" not in out
    none = search_past_incidents(ctx, PastIncidentsArgs(query="kubernetes dns outage"))
    assert none == "No similar past incidents on record."


def test_investigator_is_shown_similar_past_incidents_as_a_hint(tmp_path: Path) -> None:
    mem = PastIncidents(store(), 0.3)
    ctx = make_context(tmp_path, memory=mem)
    triage = TRIAGE.replace("payments config broke auth", "inventory bulk discount divides by zero")
    llm = ScriptedLLM([triage, tool_step("get_recent_deploys", minutes=30), FINAL])
    state = run_incident(ALERT, make_deps(llm, ctx, memory=mem))
    opening = llm.calls[1]["messages"][1]["content"]
    assert "Similar past incidents" in opening and "204dab0" in opening
    assert "hint, not proof" in opening  # memory is evidence to check, not an answer
    assert state.memory_hint is not None


def test_no_hint_when_nothing_similar_or_memory_is_off(tmp_path: Path) -> None:
    empty = PastIncidents(InMemoryStore(HashingEmbedder()), 0.3)
    for mem, enabled in ((empty, True), (PastIncidents(store(), 0.3), False)):
        ctx = make_context(tmp_path, memory=mem)
        deps = make_deps(
            ScriptedLLM([TRIAGE, tool_step("get_recent_deploys", minutes=30), FINAL]),
            ctx,
            memory=mem,
        )
        deps.cfg.memory.enabled = enabled
        state = run_incident(ALERT, deps)
        assert state.memory_hint is None


def test_memory_config_is_consistent() -> None:
    m = load_config().memory
    assert m.enabled and m.embedding_dim == HashingEmbedder().dim and 0 < m.min_similarity < 1


# ---------------------------------------------------------------------------------- remember


def done_state(status: str, tests: TestRun | None) -> IncidentState:
    return IncidentState(
        alert=ALERT,
        status=status,  # type: ignore[arg-type]
        diagnosis=Diagnosis(
            root_cause_service="inventory",
            summary=BUG.root_cause,
            mechanism=BUG.mechanism,
            evidence=["[t1]"],
            fix_class="rollback",
            confidence=0.9,
            suspected_change_ref="204dab0",
        ),
        fix=FixResult(
            plan=FixPlan(kind="rollback", service="inventory", description=BUG.resolution),
            tests=tests,
        ),
    )


def remembering(tmp_path: Path) -> tuple[Any, PastIncidents]:
    mem = PastIncidents(InMemoryStore(HashingEmbedder()), 0.3)
    return make_deps(ScriptedLLM([]), make_context(tmp_path), memory=mem), mem


def test_a_tested_and_approved_fix_is_remembered(tmp_path: Path) -> None:
    deps, mem = remembering(tmp_path)
    for status in ("pr_opened", "fix_ready"):
        out = remember(done_state(status, TestRun(ran=True, passed=True)), deps)
        assert out["remembered"] is True
    assert mem.store.count() == 1  # same incident id: one row
    assert mem.hits("bulk discount division by zero inventory", 1)[0].record.fix_class == "rollback"


@pytest.mark.parametrize(
    ("status", "tests"),
    [
        ("needs_approval", TestRun(ran=True, passed=True)),  # a human has not approved it yet
        ("fix_failed", TestRun(ran=True, passed=False)),
        ("pr_opened", TestRun(ran=True, passed=False)),
        ("pr_opened", TestRun(ran=False, passed=False)),
        ("pr_opened", None),
    ],
)
def test_unverified_outcomes_are_never_remembered(
    tmp_path: Path, status: str, tests: TestRun | None
) -> None:
    deps, mem = remembering(tmp_path)
    assert remember(done_state(status, tests), deps)["remembered"] is False
    assert mem.store.count() == 0


def test_remember_does_nothing_when_memory_is_off(tmp_path: Path) -> None:
    deps, _ = remembering(tmp_path)
    deps.memory = None
    assert remember(done_state("pr_opened", TestRun(ran=True, passed=True)), deps) == {
        "remembered": False
    }
