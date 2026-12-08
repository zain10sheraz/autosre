"""ML serving API with injected (fake) models: no MLflow, no network."""

from __future__ import annotations

import numpy as np
from fastapi.testclient import TestClient

from ml.rca.config import load_config
from ml.rca.ranker import Params, Ranker
from ml.serve.app import DetectorService, create_app
from tests.test_rca import SERIES, SERVICES, chain, make_baseline

STEPS = 12


def body(shift: dict[str, float] | None = None) -> dict[str, object]:
    series = {n: [1.0] * STEPS for n in SERIES}
    for name, delta in (shift or {}).items():
        series[name] = [1.0 + delta] * STEPS
    return {"series": series, "step_seconds": 5}


def detector() -> DetectorService:
    def score(seq: np.ndarray, step: int) -> float:  # type: ignore[type-arg]
        return float(np.abs(seq - 1.0).max())

    return DetectorService("fake", SERIES, threshold=0.5, score_fn=score)


def ranker() -> Ranker:
    return Ranker(make_baseline(), chain(), SERVICES, Params(3, 4.0, 1.0, 2.0), load_config())


def test_health_and_metrics() -> None:
    with TestClient(create_app(detector(), ranker())) as c:
        h = c.get("/health").json()
        assert h["status"] == "ok" and h["detector"] == "fake" and h["ranker"] == SERVICES
        c.post("/detect", json=body())
        text = c.get("/metrics").text
        assert 'mlserve_requests_total{method="POST",route="/detect",status="200"}' in text


def test_detect_flags_a_shifted_window() -> None:
    with TestClient(create_app(detector(), ranker())) as c:
        ok = c.post("/detect", json=body()).json()
        bad = c.post("/detect", json=body({"cpu|orders": 2.0})).json()
    assert ok["is_anomaly"] is False and bad["is_anomaly"] is True
    assert bad["score"] > bad["threshold"]


def test_rank_returns_candidates_with_evidence() -> None:
    payload = body({"cpu|payments": 3.0, "edge_err|orders|payments": 2.0})
    payload |= {
        "t_end": 2000.0,
        "changes": [
            {"ts": 1980.0, "service": "payments", "kind": "config", "ref": "c1", "summary": "tune"}
        ],
    }
    with TestClient(create_app(detector(), ranker())) as c:
        r = c.post("/rank", json=payload)
    assert r.status_code == 200
    top = r.json()["ranking"][0]
    assert top["service"] == "payments" and top["change_strength"] > 0
    assert top["recent_changes"][0]["ref"] == "c1" and top["top_series"]


def test_bad_input_is_422_and_missing_models_are_503() -> None:
    with TestClient(create_app(detector(), ranker())) as c:
        short = body()
        del short["series"]["cpu|orders"]  # type: ignore[attr-defined]
        assert c.post("/detect", json=short).status_code == 422
        ragged = body()
        ragged["series"]["cpu|orders"] = [1.0, 2.0]  # type: ignore[index]
        assert c.post("/detect", json=ragged).status_code == 422
    app = create_app(detector(), ranker())
    app.state.detector = app.state.ranker = None
    with TestClient(app) as c:
        assert c.post("/detect", json=body()).status_code == 503
        assert c.post("/rank", json=body() | {"t_end": 1.0}).status_code == 503
