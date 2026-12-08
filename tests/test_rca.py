"""Root-cause ranker: graph mining, evidence, change correlation, propagation, ranking."""

from __future__ import annotations

from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd

from ml.rca.changes import (
    ChangeEvent,
    change_strength,
    decoy_events,
    events_from_truth,
    load_episode_changes,
)
from ml.rca.config import load_config
from ml.rca.evidence import Baseline, owner_columns, series_owner, service_scores
from ml.rca.graph import build_graph
from ml.rca.ranker import Params, Ranker, propagate
from ml.rca.run import macro, pick, true_ranks

SERVICES = ["inventory", "orders", "payments"]
SERIES = [
    "cpu|orders",
    "cpu|payments",
    "cpu|inventory",
    "edge_err|orders|payments",
    "orders_by_status|failed",
]


def chain() -> nx.DiGraph:
    g = nx.DiGraph()
    g.add_nodes_from(SERVICES)
    g.add_edge("orders", "payments", calls=100)
    g.add_edge("orders", "inventory", calls=100)
    return g


def test_build_graph_reads_direction_from_client_logs() -> None:
    rows = []
    for _ in range(30):
        rows.append(
            {"service": "orders", "msg": 'HTTP Request: POST http://payments:8000/charge "200"'}
        )
        rows.append({"service": "payments", "msg": "payment approved"})
        rows.append({"service": "inventory", "msg": "reserved"})
    rows.append(
        {"service": "orders", "msg": 'HTTP Request: GET http://inventory:8000/x "200"'}
    )  # noise
    g = build_graph(pd.DataFrame(rows), min_calls=20)
    assert set(g.edges) == {("orders", "payments")}
    assert g["orders"]["payments"]["calls"] == 30
    assert set(g.nodes) == set(SERVICES)


def test_series_owner() -> None:
    assert series_owner("cpu|orders", SERVICES) == "orders"
    assert series_owner("route_p95|payments|POST|/charge", SERVICES) == "payments"
    assert series_owner("edge_err|orders|payments", SERVICES) == "payments"  # callee symptom
    assert series_owner("orders_by_status|failed", SERVICES) == "orders"
    assert series_owner("cpu|prometheus", SERVICES) is None


def make_baseline(seed: int = 0) -> Baseline:
    rng = np.random.default_rng(seed)
    seq = (1.0 + rng.normal(0, 0.05, (60, 12, len(SERIES)))).astype(np.float32)
    return Baseline.fit(seq, SERIES, load_config().anomaly)


def window(shifted: dict[str, float]) -> np.ndarray:
    x = np.full((12, len(SERIES)), 1.0, dtype=np.float32)
    for name, delta in shifted.items():
        x[:, SERIES.index(name)] += delta
    return x


def test_baseline_zscores_flag_only_shifted_series() -> None:
    b = make_baseline()
    z = b.zscores(window({"cpu|payments": 3.0})[None])[0]
    assert z[SERIES.index("cpu|payments")] > 10
    assert z[SERIES.index("cpu|orders")] < 3
    cols = owner_columns(SERIES, SERVICES)
    a = service_scores(b.zscores(window({"cpu|payments": 3.0})[None]), cols, SERVICES, 1, 4.0)[0]
    assert a[SERVICES.index("payments")] > 0.9 > a[SERVICES.index("inventory")]


def test_propagation_blames_the_anomalous_dependency_not_its_caller() -> None:
    # orders (caller) and payments (callee) both look broken: payments is the explanation.
    a = {"orders": 0.9, "payments": 0.9, "inventory": 0.0}
    pr = propagate(a, chain(), retain=1.0, epsilon=0.05, alpha=0.85)
    assert pr["payments"] > pr["orders"] > pr["inventory"]


def test_propagation_keeps_blame_on_caller_with_healthy_dependencies() -> None:
    a = {"orders": 0.9, "payments": 0.0, "inventory": 0.0}
    pr = propagate(a, chain(), retain=1.0, epsilon=0.05, alpha=0.85)
    assert max(pr, key=lambda s: pr[s]) == "orders"


def test_events_from_truth_expose_only_deploy_log_fields() -> None:
    truth = {
        "injector": "env",
        "service": "orders",
        "failure_type": "db_pool_exhaustion",
        "cause": "secret cause",
        "deploy_ref": "config-c2f582d",
        "injected_at": "2026-12-07T04:25:32.009449Z",
        "reverted_at": "2026-12-07T04:27:40.698563Z",
        "params": {"release_note": "orders config: tune database connection pool"},
    }
    inject, revert = events_from_truth(truth)
    assert (inject.service, inject.kind, inject.ref) == ("orders", "config", "config-c2f582d")
    assert revert.summary.startswith("revert:") and revert.ts > inject.ts
    blob = inject.model_dump_json() + revert.model_dump_json()
    assert "db_pool_exhaustion" not in blob and "secret" not in blob


def test_load_episode_changes_handles_normal_and_missing_episodes(tmp_path: Path) -> None:
    (tmp_path / "normal-01").mkdir()
    (tmp_path / "normal-01" / "truth.json").write_text('{"failure_type": null}')
    assert load_episode_changes(tmp_path, "normal-01") == []
    assert load_episode_changes(tmp_path, "does-not-exist") == []


def test_change_strength_decays_and_respects_lookback() -> None:
    e = [ChangeEvent(ts=1000.0, service="orders", kind="code", ref="r", summary="s")]
    fresh = change_strength(e, "orders", 1010.0, lookback=300, decay=120)
    older = change_strength(e, "orders", 1200.0, lookback=300, decay=120)
    assert 1 >= fresh > older > 0
    assert change_strength(e, "orders", 1400.0, 300, 120) == 0.0  # outside lookback
    assert change_strength(e, "orders", 990.0, 300, 120) == 0.0  # change is in the future
    assert change_strength(e, "payments", 1010.0, 300, 120) == 0.0  # other service


def test_decoys_are_seeded_and_inside_the_lookback() -> None:
    a = decoy_events(np.random.default_rng(1), SERVICES, 5000.0, 300, 3)
    b = decoy_events(np.random.default_rng(1), SERVICES, 5000.0, 300, 3)
    assert a == b and all(4700 <= e.ts <= 5000 for e in a)


def test_true_ranks_count_ties_against_the_ranker() -> None:
    scores = np.array([[1.0, 1.0, 0.0], [0.2, 0.9, 0.1]])
    assert list(true_ranks(scores, np.array([0, 0]))) == [2, 2]  # row 0 ties


def test_macro_weights_each_episode_equally_and_pick_prefers_earlier_on_ties() -> None:
    ranks = np.array([1, 1, 1, 3])  # episode a: 3 windows all correct, b: 1 window wrong
    eps = np.array(["a", "a", "a", "b"])
    m = macro(ranks, eps, np.ones(4, dtype=bool))
    assert m["top1"] == 0.5 and m["episodes"] == 2.0
    assert pick(np.array([ranks, ranks]), eps, np.ones(4, dtype=bool)) == 0


def test_ranker_end_to_end_and_json_round_trip() -> None:
    cfg = load_config()
    r = Ranker(make_baseline(), chain(), SERVICES, Params(3, 4.0, 1.0, 2.0), cfg)
    x = window({"cpu|payments": 3.0, "edge_err|orders|payments": 2.0, "cpu|orders": 1.5})
    top = r.rank(x, t_end=2000.0)
    assert top[0].service == "payments" and top[0].top_series[0][0].endswith("payments")
    # a fresh deploy to inventory outweighs equal anomaly evidence
    change = [ChangeEvent(ts=1990.0, service="inventory", kind="code", ref="x", summary="s")]
    y = window({"cpu|inventory": 1.0, "cpu|payments": 1.0})
    assert r.rank(y, 2000.0, change)[0].service == "inventory"
    again = Ranker.from_json(r.to_json(), cfg)
    assert [c.service for c in again.rank(x, 2000.0)] == [c.service for c in top]
