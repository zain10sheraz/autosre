"""Train, calibrate and evaluate every detector; log to MLflow; register the best.

uv run python -m ml.detection.train [--no-register]
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from typing import Any

import mlflow
import mlflow.pytorch
import mlflow.sklearn
import pandas as pd

from ml.dataset.config import load_config as dataset_config
from ml.detection.config import DetectionConfig, load_config
from ml.detection.data import Detector, WindowData, load_windows, split_windows
from ml.detection.metrics import Factory, evaluate, oof_threshold, recall_by_label
from ml.detection.models import IsolationForestDetector, LSTMAutoencoderDetector
from ml.logs.patterns import LogPatternDetector

ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "docs" / "results" / "detection.md"
log = logging.getLogger("ml.detection")


def build_factories(cfg: DetectionConfig, logs: pd.DataFrame) -> dict[str, Factory]:
    patterns = LogPatternDetector(logs, cfg.log_patterns)  # mining is done once; fit() resets it
    return {
        "isolation_forest": lambda: IsolationForestDetector(cfg.isolation_forest, cfg.seed),
        "lstm_autoencoder": lambda: LSTMAutoencoderDetector(cfg.lstm_autoencoder, cfg.seed),
        "log_patterns": lambda: patterns,
    }


def run_one(
    name: str,
    factory: Factory,
    cfg: DetectionConfig,
    pool: WindowData,
    test: WindowData,
) -> tuple[dict[str, Any], Detector]:
    threshold = oof_threshold(factory, pool, cfg.threshold.folds)
    detector = factory()
    detector.fit(pool.take(~pool.y))  # healthy windows only
    scores = detector.score(test)
    metrics = evaluate(scores, test.y, threshold)
    return {
        "name": name,
        "metrics": metrics,
        "recall_by_type": recall_by_label(scores, test.meta, threshold),
    }, detector


def log_to_mlflow(
    cfg: DetectionConfig,
    result: dict[str, Any],
    detector: Detector,
    n_train: int,
    n_test: int,
    series: list[str],
    step_seconds: int,
) -> str:
    """One MLflow run per model; returns the model URI of the logged artifact (if any)."""
    with mlflow.start_run(run_name=result["name"]):
        mlflow.log_params(
            {
                "model": result["name"],
                "seed": cfg.seed,
                "threshold_folds": cfg.threshold.folds,
                "train_healthy_windows": n_train,
                "test_windows": n_test,
                **{f"cfg.{k}": v for k, v in getattr(cfg, result["name"]).model_dump().items()},
            }
        )
        mlflow.log_metrics({k: v for k, v in result["metrics"].items() if v == v})  # drop NaN
        mlflow.log_metrics({f"recall.{k}": v for k, v in result["recall_by_type"].items()})
        mlflow.log_dict(result, "result.json")
        # What the serving API needs to rebuild the exact model input.
        mlflow.log_dict(
            {
                "series": series,
                "step_seconds": step_seconds,
                "top_k": cfg.lstm_autoencoder.top_k_series,
            },
            "serving.json",
        )
        model_uri = ""
        if isinstance(detector, IsolationForestDetector):
            # Types the skops serializer cannot vouch for; we trained and saved this file ourselves.
            model_uri = mlflow.sklearn.log_model(
                detector.pipeline,
                name="model",
                skops_trusted_types=["sklearn.tree._tree.Tree", "numpy.dtype"],
            ).model_uri
        elif isinstance(detector, LSTMAutoencoderDetector) and detector.model is not None:
            # "pt2" needs a traced example input and may not export LSTMs; torch.save pickling is
            # fine for artifacts we produce and load ourselves (never load untrusted ones).
            model_uri = mlflow.pytorch.log_model(
                detector.model, name="model", serialization_format="pickle"
            ).model_uri
        return model_uri


def markdown(results: list[dict[str, Any]], n_train: int, n_test: int, n_anom: int) -> str:
    rows = [
        "| model | precision | recall | F1 | AUROC | AUPRC | false-positive rate |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        m = r["metrics"]
        rows.append(
            f"| {r['name']} | {m['precision']:.3f} | {m['recall']:.3f} | {m['f1']:.3f} | "
            f"{m['auroc']:.3f} | {m['auprc']:.3f} | {m['false_positive_rate']:.3f} |"
        )
    types = sorted({t for r in results for t in r["recall_by_type"]})
    rows += ["", "Recall by failure type (share of that type's test windows that alerted):", ""]
    rows += ["| model | " + " | ".join(types) + " |", "| --- |" + " --- |" * len(types)]
    for r in results:
        rows.append(
            f"| {r['name']} | "
            + " | ".join(f"{r['recall_by_type'].get(t, float('nan')):.2f}" for t in types)
            + " |"
        )
    header = (
        "# Detection results\n\n"
        f"Trained on {n_train} healthy windows (episodes 1-2 of each type). "
        f"Evaluated on the held-out episode 3 of each type: {n_test} windows, {n_anom} faulty.\n"
        "Each alert threshold maximises recall minus false-positive rate on out-of-fold "
        "scores of the training episodes (the test split never picks it). Windows overlap, so "
        "the test set holds only ~7 independent episodes: read differences of a few points "
        "as noise.\n\n"
    )
    return header + "\n".join(rows) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-register", action="store_true", help="skip the model registry")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    cfg = load_config()
    data_dir = ROOT / cfg.data_dir
    step = dataset_config().step_seconds
    pool, test = split_windows(load_windows(data_dir, step))
    n_healthy = int((~pool.y).sum())
    logs = pd.read_parquet(data_dir / "logs.parquet")
    log.info("train healthy=%d  test=%d (%d faulty)", n_healthy, len(test), int(test.y.sum()))

    mlflow.set_tracking_uri(f"sqlite:///{ROOT / 'mlflow.db'}")
    mlflow.set_experiment(cfg.mlflow.experiment)

    results: list[dict[str, Any]] = []
    uris: dict[str, str] = {}
    for name, factory in build_factories(cfg, logs).items():
        result, detector = run_one(name, factory, cfg, pool, test)
        uris[name] = log_to_mlflow(cfg, result, detector, n_healthy, len(test), test.series, step)
        m = result["metrics"]
        log.info(
            "%-17s P=%.3f R=%.3f F1=%.3f AUROC=%.3f FPR=%.3f",
            name,
            m["precision"],
            m["recall"],
            m["f1"],
            m["auroc"],
            m["false_positive_rate"],
        )
        results.append(result)

    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(markdown(results, n_healthy, len(test), int(test.y.sum())))
    (REPORT.parent / "detection.json").write_text(json.dumps(results, indent=2) + "\n")

    registrable = [r for r in results if uris.get(r["name"])]
    best = max(registrable, key=lambda r: r["metrics"]["f1"])
    if not args.no_register:
        version = mlflow.register_model(uris[best["name"]], cfg.mlflow.registered_model)
        log.info(
            "registered %s as %s v%s", best["name"], cfg.mlflow.registered_model, version.version
        )
    log.info("report: %s", REPORT)


if __name__ == "__main__":
    main()
