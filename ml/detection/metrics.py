"""Threshold calibration and evaluation shared by every detector."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import numpy.typing as npt
import pandas as pd
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.model_selection import GroupKFold

from ml.detection.data import Detector, WindowData

Factory = Callable[[], Detector]


def best_youden_threshold(scores: npt.NDArray[np.float64], y: npt.NDArray[np.bool_]) -> float:
    """Threshold t (alert if score > t) maximising recall - false-positive rate; ties go higher.

    F1 is a bad objective here: the training pool is mostly faulty windows, so "alert on
    everything" already scores F1 ~ 0.8. Recall - FPR ignores class balance, and production
    traffic is overwhelmingly healthy, so false alarms must be priced in.
    """
    values = np.unique(scores)
    candidates = np.concatenate([[values[0] - 1.0], (values[:-1] + values[1:]) / 2])
    best_t, best_j = float(candidates[-1]), -2.0
    for t in candidates:
        m = evaluate(scores, y, float(t))
        j = m["recall"] - m["false_positive_rate"]
        if j >= best_j:
            best_t, best_j = float(t), j
    return best_t


def oof_threshold(factory: Factory, pool: WindowData, folds: int) -> float:
    """Alert threshold chosen on out-of-fold scores of the TRAINING split only.

    `pool` holds every window of the training episodes (healthy and faulty). Split by episode
    (GroupKFold): fit on the healthy windows of the other episodes, score the held-out episodes,
    pool those scores and take the threshold with the best recall - FPR. In-sample scores would
    be too low (the model has memorised them), and the test split is never touched.
    """
    scores = np.full(len(pool), np.nan)
    n_groups = len(set(pool.groups))
    for train_idx, held_idx in GroupKFold(n_splits=min(folds, n_groups)).split(
        np.zeros(len(pool)), groups=pool.groups
    ):
        seen = pool.take(train_idx)
        detector = factory()
        detector.fit(seen.take(~seen.y))
        scores[held_idx] = detector.score(pool.take(held_idx))
    return best_youden_threshold(scores, pool.y)


def evaluate(
    scores: npt.NDArray[np.float64], y: npt.NDArray[np.bool_], threshold: float
) -> dict[str, float]:
    """Window-level precision / recall / F1 at `threshold`, plus threshold-free AUROC / AUPRC."""
    pred = scores > threshold
    tp = float(np.sum(pred & y))
    fp = float(np.sum(pred & ~y))
    fn = float(np.sum(~pred & y))
    tn = float(np.sum(~pred & ~y))
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "false_positive_rate": fp / (fp + tn) if fp + tn else 0.0,
        "auroc": float(roc_auc_score(y, scores)) if 0 < y.sum() < len(y) else float("nan"),
        "auprc": float(average_precision_score(y, scores)) if y.any() else float("nan"),
        "threshold": float(threshold),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
    }


def recall_by_label(
    scores: npt.NDArray[np.float64], meta: pd.DataFrame, threshold: float
) -> dict[str, float]:
    """Share of each failure type's windows that raised an alert."""
    faulty = meta[meta["is_anomaly"].astype(bool)].copy()
    faulty["hit"] = scores[faulty.index.to_numpy()] > threshold
    return {str(k): float(v) for k, v in faulty.groupby("label")["hit"].mean().items()}
