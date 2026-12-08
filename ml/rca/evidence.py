"""Per-service anomaly evidence from metric windows."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from ml.rca.config import AnomalyCfg

Array = npt.NDArray[np.float64]


def series_owner(name: str, services: list[str]) -> str | None:
    """Which service a series is evidence about.

    `cpu|orders` -> orders. An edge series `edge_err|orders|payments` is a *callee* symptom as
    seen from the caller, so it counts as evidence about the callee (payments): the caller's own
    series already carry the caller's symptoms. Business counters belong to orders.
    """
    parts = name.split("|")
    if parts[0].startswith("edge_") and len(parts) >= 3 and parts[2] in services:
        return parts[2]
    if parts[0] == "orders_by_status":
        return "orders" if "orders" in services else None
    return parts[1] if len(parts) > 1 and parts[1] in services else None


@dataclass
class Baseline:
    """Healthy mean/std of each series' window-average, used to z-score new windows."""

    series: list[str]
    mean: Array
    std: Array
    z_clip: float

    @classmethod
    def fit(
        cls, sequences: npt.NDArray[np.float32], series: list[str], cfg: AnomalyCfg
    ) -> Baseline:
        level = sequences.astype(np.float64).mean(axis=1)  # (windows, series)
        mean = level.mean(axis=0)
        std = np.maximum.reduce(
            [
                level.std(axis=0),
                cfg.std_floor_rel * np.abs(mean),
                np.full_like(mean, cfg.std_floor_abs),
            ]
        )
        return cls(series=series, mean=mean, std=std, z_clip=cfg.z_clip)

    def zscores(self, sequences: npt.NDArray[np.float32]) -> Array:
        """|z| of each series' window-average vs healthy, clipped. Shape (windows, series)."""
        level = sequences.astype(np.float64).mean(axis=1)
        return np.asarray(np.minimum(np.abs(level - self.mean) / self.std, self.z_clip))


def owner_columns(series: list[str], services: list[str]) -> dict[str, list[int]]:
    cols: dict[str, list[int]] = {s: [] for s in services}
    for j, name in enumerate(series):
        owner = series_owner(name, services)
        if owner is not None:
            cols[owner].append(j)
    return cols


def service_scores(
    z: Array, cols: dict[str, list[int]], services: list[str], top_k: int, tau: float
) -> Array:
    """Anomaly per service in [0, 1): mean of its top-k series z-scores, squashed.

    Returns shape (windows, services), column order = `services`.
    """
    out = np.zeros((len(z), len(services)))
    for i, svc in enumerate(services):
        if not cols[svc]:
            continue
        top = np.sort(z[:, cols[svc]], axis=1)[:, ::-1][:, :top_k]
        out[:, i] = 1.0 - np.exp(-top.mean(axis=1) / tau)
    return out
