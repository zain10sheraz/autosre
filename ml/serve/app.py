"""ML serving API: `/detect` (is this window anomalous?) and `/rank` (which service is the cause?).

    uv run uvicorn ml.serve.app:app --port 8100

Both endpoints take the same body: the last window of metrics as {series name: [values]}
(the raw series the dataset uses, 12 samples 5 s apart). The service applies the same
preprocessing as training, so callers never need to know about it.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import mlflow
import mlflow.pytorch
import mlflow.sklearn
import numpy as np
import numpy.typing as npt
from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, Field

from ml.detection.data import stationarize, summary_features
from ml.detection.models import lstm_scores
from ml.rca.changes import ChangeEvent
from ml.rca.config import load_config as load_rca_config
from ml.rca.ranker import Ranker

ROOT = Path(__file__).resolve().parents[2]
log = logging.getLogger("ml.serve")

REQUESTS = Counter("mlserve_requests_total", "Requests", ["route", "method", "status"])
LATENCY = Histogram("mlserve_request_duration_seconds", "Request latency", ["route"])


class WindowIn(BaseModel):
    series: dict[str, list[float]] = Field(description="series name -> samples (oldest first)")
    step_seconds: int = Field(default=5, gt=0)


class RankIn(WindowIn):
    t_end: float = Field(description="unix time of the window end; changes are matched against it")
    changes: list[ChangeEvent] = Field(default_factory=list)


class DetectOut(BaseModel):
    model: str
    score: float
    threshold: float
    is_anomaly: bool


class CandidateOut(BaseModel):
    service: str
    score: float
    anomaly: float
    change_strength: float
    top_series: list[tuple[str, float]]
    recent_changes: list[ChangeEvent]


class RankOut(BaseModel):
    ranking: list[CandidateOut]


@dataclass
class DetectorService:
    """A trained detector plus everything needed to turn a raw window into a score."""

    name: str
    series: list[str]
    threshold: float
    score_fn: Callable[[npt.NDArray[np.float32], int], float]  # (steps, series) -> score


def to_matrix(body: WindowIn, names: list[str]) -> npt.NDArray[np.float32]:
    """(steps, series) in the model's series order; 422 if anything is missing or ragged."""
    missing = [n for n in names if n not in body.series]
    if missing:
        raise HTTPException(
            422, f"missing series: {missing[:5]}{' ...' if len(missing) > 5 else ''}"
        )
    lengths = {len(body.series[n]) for n in names}
    if len(lengths) != 1 or 0 in lengths:
        raise HTTPException(422, f"all series need the same non-zero length, got {sorted(lengths)}")
    return np.stack([np.asarray(body.series[n], dtype=np.float32) for n in names], axis=1)


def load_detector(tracking_uri: str, model_name: str) -> DetectorService:
    """Latest registered detector from MLflow (model, threshold and input spec of its run)."""
    mlflow.set_tracking_uri(tracking_uri)
    client = mlflow.MlflowClient()
    version = max(
        client.search_model_versions(f"name='{model_name}'"), key=lambda v: int(v.version)
    )
    run = client.get_run(str(version.run_id))
    spec = mlflow.artifacts.load_dict(f"runs:/{run.info.run_id}/serving.json")
    threshold = float(run.data.metrics["threshold"])
    kind = run.data.params["model"]
    series = list(spec["series"])
    uri = f"models:/{model_name}/{version.version}"

    if kind == "lstm_autoencoder":
        model = mlflow.pytorch.load_model(uri)
        top_k = int(spec["top_k"])

        def score(seq: npt.NDArray[np.float32], step: int) -> float:
            x = stationarize(seq[None], series, step)
            return float(lstm_scores(model, x, top_k)[0])

    elif kind == "isolation_forest":
        pipeline = mlflow.sklearn.load_model(uri)

        def score(seq: npt.NDArray[np.float32], step: int) -> float:
            x = stationarize(seq[None], series, step).astype(np.float64)
            return float(-pipeline.score_samples(summary_features(x, step))[0])

    else:
        raise RuntimeError(f"registered model has unsupported kind {kind!r}")
    return DetectorService(kind, series, threshold, score)


def load_ranker(path: Path) -> Ranker:
    return Ranker.from_json(json.loads(path.read_text()), load_rca_config())


def create_app(detector: DetectorService | None = None, ranker: Ranker | None = None) -> FastAPI:
    """Build the app. Pass detector/ranker to inject them (tests); otherwise load at startup."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if detector is None:
            uri = os.environ.get("MLFLOW_TRACKING_URI", f"sqlite:///{ROOT / 'mlflow.db'}")
            try:
                app.state.detector = load_detector(
                    uri, os.environ.get("DETECTOR_NAME", "autosre-detector")
                )
            except Exception:
                log.exception("detector not loaded")
        if ranker is None:
            path = Path(os.environ.get("RCA_MODEL_PATH", ROOT / "data/processed/rca_model.json"))
            try:
                app.state.ranker = load_ranker(path)
            except Exception:
                log.exception("ranker not loaded")
        yield

    app = FastAPI(title="AutoSRE ML service", lifespan=lifespan)
    app.state.detector = detector
    app.state.ranker = ranker

    @app.middleware("http")
    async def red_metrics(request: Request, call_next: Callable[[Request], Any]) -> Response:
        start = time.perf_counter()
        status = 500
        try:
            response: Response = await call_next(request)
            status = response.status_code
            return response
        finally:
            route = request.scope.get("route")
            path = getattr(route, "path", request.url.path)
            REQUESTS.labels(path, request.method, str(status)).inc()
            LATENCY.labels(path).observe(time.perf_counter() - start)

    @app.get("/health")
    def health() -> dict[str, Any]:
        d: DetectorService | None = app.state.detector
        r: Ranker | None = app.state.ranker
        return {
            "status": "ok",
            "detector": d.name if d else None,
            "ranker": r.services if r else None,
        }

    @app.get("/metrics")
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.post("/detect", response_model=DetectOut)
    def detect(body: WindowIn) -> DetectOut:
        d: DetectorService | None = app.state.detector
        if d is None:
            raise HTTPException(503, "no detector loaded (run `make detect-train` first)")
        score = d.score_fn(to_matrix(body, d.series), body.step_seconds)
        return DetectOut(
            model=d.name, score=score, threshold=d.threshold, is_anomaly=score > d.threshold
        )

    @app.post("/rank", response_model=RankOut)
    def rank(body: RankIn) -> RankOut:
        r: Ranker | None = app.state.ranker
        if r is None:
            raise HTTPException(503, "no ranker loaded (run `make rca-eval` first)")
        seq = to_matrix(body, r.baseline.series)
        x = stationarize(seq[None], r.baseline.series, body.step_seconds)[0]
        candidates = r.rank(x, body.t_end, body.changes)
        return RankOut(ranking=[CandidateOut(**c.__dict__) for c in candidates])

    return app


app = create_app()
