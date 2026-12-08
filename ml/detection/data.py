"""Load the labelled windows built by `python -m ml.dataset windows`."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np
import numpy.typing as npt
import pandas as pd

from ml.dataset.windows import STATS, window_stats

Array = npt.NDArray[np.float64]

TRANSITION = "transition"
META_COLS = [
    "window_id",
    "episode_id",
    "split",
    "t_start",
    "t_end",
    "label",
    "is_anomaly",
    "root_service",
]


@dataclass(frozen=True)
class WindowData:
    """Aligned per-window views: metadata, summary-stat features and raw sequences."""

    meta: pd.DataFrame
    features: Array  # (n, n_features) summary stats, may contain NaN
    sequences: npt.NDArray[np.float32]  # (n, steps, n_series), gaps already filled
    feature_names: list[str]
    series: list[str]

    def __len__(self) -> int:
        return len(self.meta)

    @property
    def y(self) -> npt.NDArray[np.bool_]:
        return np.asarray(self.meta["is_anomaly"].to_numpy(dtype=bool), dtype=np.bool_)

    @property
    def groups(self) -> npt.NDArray[np.str_]:
        return np.asarray(self.meta["episode_id"].to_numpy(dtype=str), dtype=np.str_)

    def take(self, idx: npt.NDArray[np.intp] | npt.NDArray[np.bool_]) -> WindowData:
        return WindowData(
            meta=self.meta.iloc[idx].reset_index(drop=True),
            features=self.features[idx],
            sequences=self.sequences[idx],
            feature_names=self.feature_names,
            series=self.series,
        )


class Detector(Protocol):
    """Anything that learns what healthy looks like and scores how far a window is from it."""

    name: str

    def fit(self, train: WindowData) -> None: ...

    def score(self, data: WindowData) -> npt.NDArray[np.float64]:
        """Higher = more anomalous."""
        ...


EXCLUDED_SERIES_SUFFIX = "|prometheus"  # the monitor itself; never the target of a fault
DELTA_PREFIXES = ("rss_mb|",)  # level drifts between episodes; growth *within* a window is signal
UPTIME_PREFIX = "uptime_s|"  # absolute value is just "how long since the stack started"


def stationarize(
    seqs: npt.NDArray[np.float32], series: list[str], step_seconds: int
) -> npt.NDArray[np.float32]:
    """Replace series whose absolute level identifies the *episode* with within-window change.

    Healthy windows from different episodes differ hugely in uptime_s and noticeably in rss_mb
    (the stack had been running for different lengths), so a detector given raw levels learns
    "unfamiliar episode" instead of "unfamiliar behaviour". Instead:
      uptime_s -> uptime - first - elapsed   (0 while running, large negative after a restart)
      rss_mb   -> rss - first                (0 when flat, positive while leaking)
    """
    out = seqs.copy()
    elapsed = (np.arange(seqs.shape[1]) * step_seconds)[None, :].astype(np.float32)
    for j, name in enumerate(series):
        if name.startswith(UPTIME_PREFIX):
            out[:, :, j] = seqs[:, :, j] - seqs[:, :1, j] - elapsed
        elif name.startswith(DELTA_PREFIXES):
            out[:, :, j] = seqs[:, :, j] - seqs[:, :1, j]
    return out


def summary_features(observed: Array, step_seconds: int) -> Array:
    """Per-window statistics (mean/std/min/max/last/slope/nan_frac per series), flattened.

    `observed` is (windows, steps, series) with NaN where a sample is missing. Shared by training
    and by the serving API so both compute features identically.
    """
    stats = window_stats(observed, step_seconds)
    return np.stack([stats[stat] for stat in STATS], axis=2).reshape(len(observed), -1)


def load_windows(data_dir: Path, step_seconds: int) -> WindowData:
    """All usable windows (transition windows are excluded: they are neither healthy nor faulty).

    Sequences are made stationary (see `stationarize`) and the Isolation Forest's summary
    statistics are recomputed from them, so both model families see the same signal.
    """
    frame = pd.read_parquet(data_dir / "windows.parquet")
    seqs = np.load(data_dir / "sequences.npy")
    mask = np.load(data_dir / "sequence_mask.npy")
    if not len(frame) == len(seqs) == len(mask):
        raise ValueError(f"windows ({len(frame)}) and sequences ({len(seqs)}) are misaligned")
    all_series = [
        str(s) for s in json.loads((data_dir / "sequence_index.json").read_text())["series"]
    ]
    keep = (frame["label"] != TRANSITION).to_numpy()
    cols = np.array([not s.endswith(EXCLUDED_SERIES_SUFFIX) for s in all_series])
    series = [s for s, c in zip(all_series, cols, strict=True) if c]
    seq = stationarize(seqs[keep][:, :, cols].astype(np.float32), series, step_seconds)
    observed = np.where(mask[keep][:, :, cols], seq, np.nan).astype(np.float64)
    features = summary_features(observed, step_seconds)
    names = [f"{s}__{stat}" for s in series for stat in STATS]
    return WindowData(
        meta=frame.loc[keep, META_COLS].reset_index(drop=True),
        features=features,
        sequences=seq,
        feature_names=names,
        series=series,
    )


def split_windows(data: WindowData) -> tuple[WindowData, WindowData]:
    """(training-episode windows, held-out test-episode windows); healthy and faulty in both.

    Split by *episode*: windows overlap by 50 s, so a random window split would leak. Models
    are fitted on the healthy windows of the training pool only.
    """
    split = data.meta["split"].to_numpy()
    return data.take(split == "train"), data.take(split == "test")
