"""Slice raw episodes into labelled fixed-length windows.

Inputs : data/raw/<episode>/{metrics.parquet, logs.jsonl.gz, truth.json, meta.json}
Outputs: windows.parquet (one row per window: labels + summary statistics),
         sequences.npy / sequence_mask.npy ([windows, steps, series], for the LSTM),
         sequence_index.json (series names), logs.parquet (labelled log lines), summary.json.

Labels come only from the ground-truth fault interval, never from the metrics themselves.
Windows that straddle the fault boundary or sit in the recovery period are labelled
'transition' so models are neither trained nor scored on ambiguous data.
"""

from __future__ import annotations

import gzip
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .config import PROCESSED_DIR, RAW_DIR, DatasetConfig, WindowConfig, load_config

STATS = ("mean", "std", "min", "max", "last", "slope", "nan_frac")


@dataclass
class RawEpisode:
    id: str
    kind: str
    failure_type: str | None
    root_service: str | None
    fix_class: str | None
    users: int
    split: str
    t_start: float
    injected_at: float | None
    reverted_at: float | None
    metrics: pd.DataFrame  # long: series, ts, value
    log_path: Path


def label_window(
    w_start: float, w_end: float, ep: RawEpisode, cfg: WindowConfig
) -> tuple[str, float]:
    """(label, fault_fraction) for the window [w_start, w_end)."""
    if ep.injected_at is None or ep.reverted_at is None or ep.failure_type is None:
        return "normal", 0.0
    overlap = max(0.0, min(w_end, ep.reverted_at) - max(w_start, ep.injected_at))
    fraction = overlap / (w_end - w_start)
    if fraction >= cfg.min_fault_fraction:
        return ep.failure_type, fraction
    if fraction > 0:
        return cfg.transition_label, fraction  # straddles the start of the fault
    if ep.reverted_at <= w_start < ep.reverted_at + cfg.recovery_seconds:
        return cfg.transition_label, 0.0  # still recovering from the fault
    return "normal", 0.0


def label_timestamp(ts: float, ep: RawEpisode, cfg: WindowConfig) -> str:
    if ep.injected_at is None or ep.reverted_at is None or ep.failure_type is None:
        return "normal"
    if ep.injected_at <= ts <= ep.reverted_at:
        return ep.failure_type
    if ep.reverted_at < ts <= ep.reverted_at + cfg.recovery_seconds:
        return cfg.transition_label
    return "normal"


def load_episodes(raw_dir: Path) -> list[RawEpisode]:
    episodes: list[RawEpisode] = []
    for meta_path in sorted(raw_dir.glob("*/meta.json")):
        meta = json.loads(meta_path.read_text())
        if meta.get("status") != "complete":
            continue
        d = meta_path.parent
        truth = json.loads((d / "truth.json").read_text())
        ep = meta["episode"]
        episodes.append(
            RawEpisode(
                id=ep["id"],
                kind=ep["kind"],
                failure_type=ep["failure_type"],
                root_service=truth.get("service"),
                fix_class=truth.get("fix_class"),
                users=ep["users"],
                split=ep["split"],
                t_start=meta["t_start"],
                injected_at=meta["injected_at"],
                reverted_at=meta["reverted_at"],
                metrics=pd.read_parquet(d / "metrics.parquet"),
                log_path=d / "logs.jsonl.gz",
            )
        )
    return episodes


def series_universe(episodes: list[RawEpisode]) -> list[str]:
    names: set[str] = set()
    for ep in episodes:
        names.update(ep.metrics["series"].unique())
    return sorted(names)


def episode_grid(ep: RawEpisode, step: int) -> np.ndarray:
    last = float(ep.metrics["ts"].max())
    count = int((last - ep.t_start) // step) + 1
    return ep.t_start + step * np.arange(count, dtype=np.float64)


def wide_frame(
    ep: RawEpisode, series: list[str], grid: np.ndarray, cfg: DatasetConfig
) -> np.ndarray:
    """[time, series] matrix on the episode grid. Absent counters/ratios become 0."""
    zero_metrics = {m.name for m in cfg.metrics if m.absent == "zero"}
    wide = (
        ep.metrics.drop_duplicates(["series", "ts"])
        .pivot(index="ts", columns="series", values="value")
        .reindex(index=grid, columns=series)
    )
    for col in series:
        if col.split("|", 1)[0] in zero_metrics:
            wide[col] = wide[col].fillna(0.0)
    matrix: np.ndarray = wide.to_numpy(dtype=np.float64)
    return matrix


def window_stats(x: np.ndarray, step: int) -> dict[str, np.ndarray]:
    """NaN-aware per-window statistics. x has shape [windows, steps, series]."""
    valid = ~np.isnan(x)
    count = valid.sum(axis=1)
    filled = np.where(valid, x, 0.0)
    safe = np.maximum(count, 1)
    mean = filled.sum(axis=1) / safe
    dev = np.where(valid, x - mean[:, None, :], 0.0)
    std = np.sqrt((dev**2).sum(axis=1) / safe)
    t = (np.arange(x.shape[1]) * step)[None, :, None].astype(np.float64)
    t_mean = (np.where(valid, t, 0.0)).sum(axis=1) / safe
    t_dev = np.where(valid, t - t_mean[:, None, :], 0.0)
    var_t = (t_dev**2).sum(axis=1)
    slope = np.divide((t_dev * dev).sum(axis=1), var_t, out=np.zeros_like(mean), where=var_t > 0)
    last_idx = x.shape[1] - 1 - np.argmax(valid[:, ::-1, :], axis=1)
    last = np.take_along_axis(x, last_idx[:, None, :], axis=1)[:, 0, :]
    out = {
        "mean": mean,
        "std": std,
        "min": np.where(valid, x, np.inf).min(axis=1),
        "max": np.where(valid, x, -np.inf).max(axis=1),
        "last": last,
        "slope": slope,
        "nan_frac": 1.0 - count / x.shape[1],
    }
    empty = count == 0
    for key in ("mean", "std", "min", "max", "last", "slope"):
        out[key] = np.where(empty, np.nan, out[key])
    return out


def fill_sequences(x: np.ndarray) -> np.ndarray:
    """Forward-fill gaps inside each window; anything still missing becomes 0."""
    out = x.copy()
    for k in range(1, out.shape[1]):
        gap = np.isnan(out[:, k, :])
        out[:, k, :] = np.where(gap, out[:, k - 1, :], out[:, k, :])
    filled: np.ndarray = np.nan_to_num(out, nan=0.0)
    return filled


def build_windows(cfg: DatasetConfig, episodes: list[RawEpisode]) -> dict[str, Any]:
    step, wc = cfg.step_seconds, cfg.windows
    steps = cfg.samples_per_window
    series = series_universe(episodes)
    stride_steps = wc.stride_seconds // step
    rows: list[dict[str, Any]] = []
    chunks: list[np.ndarray] = []
    for ep in episodes:
        grid = episode_grid(ep, step)
        values = wide_frame(ep, series, grid, cfg)
        for i in range(0, len(grid) - steps + 1, stride_steps):
            w_start = float(grid[i])
            w_end = w_start + wc.length_seconds
            label, fraction = label_window(w_start, w_end, ep, wc)
            rows.append(
                {
                    "window_id": f"{ep.id}@{int(w_start - ep.t_start):04d}",
                    "episode_id": ep.id,
                    "episode_kind": ep.kind,
                    "split": ep.split,
                    "t_start": w_start,
                    "t_end": w_end,
                    "label": label,
                    "is_anomaly": label not in ("normal", wc.transition_label),
                    "fault_fraction": round(fraction, 4),
                    "root_service": ep.root_service if label == ep.failure_type else None,
                    "fix_class": ep.fix_class if label == ep.failure_type else None,
                    "users": ep.users,
                }
            )
            chunks.append(values[i : i + steps])
    x = np.stack(chunks) if chunks else np.empty((0, steps, len(series)))
    stats = window_stats(x, step)
    frame = pd.DataFrame(rows)
    feature_cols = {
        f"{name}__{stat}": stats[stat][:, j] for j, name in enumerate(series) for stat in STATS
    }
    frame = pd.concat([frame, pd.DataFrame(feature_cols)], axis=1)
    return {
        "frame": frame,
        "sequences": fill_sequences(x).astype(np.float32),
        "mask": ~np.isnan(x),
        "series": series,
    }


def parse_log_line(line: str) -> dict[str, Any]:
    try:
        doc = json.loads(line)
    except json.JSONDecodeError:
        return {"msg": line, "is_json": False}
    if not isinstance(doc, dict):
        return {"msg": line, "is_json": False}
    return {
        "msg": doc.get("msg"),
        "logger": doc.get("logger"),
        "route": doc.get("route"),
        "status": None if doc.get("status") is None else str(doc["status"]),
        "duration_ms": doc.get("duration_ms"),
        "trace_id": doc.get("trace_id"),
        "is_json": True,
    }


def build_logs(cfg: DatasetConfig, episodes: list[RawEpisode]) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for ep in episodes:
        with gzip.open(ep.log_path, "rt") as fh:
            for raw in fh:
                rec = json.loads(raw)
                ts = rec["ts_ns"] / 1e9
                rows.append(
                    {
                        "episode_id": ep.id,
                        "split": ep.split,
                        "ts": ts,
                        "service": rec["service"],
                        "level": rec["level"],
                        "line": rec["line"],
                        "label": label_timestamp(ts, ep, cfg.windows),
                        **parse_log_line(rec["line"]),
                    }
                )
    frame = pd.DataFrame(rows)
    if len(frame):
        frame = frame.sort_values(["episode_id", "ts", "service"], kind="stable")
    return frame.reset_index(drop=True)


def summarize(
    frame: pd.DataFrame, logs: pd.DataFrame, series: list[str], cfg: DatasetConfig
) -> dict[str, Any]:
    wc = cfg.windows
    usable = frame[frame["label"] != wc.transition_label]
    by_label = usable.groupby("label").size().to_dict()
    by_split = {
        split: {str(k): int(v) for k, v in grp.groupby("label").size().items()}
        for split, grp in usable.groupby("split")
    }
    return {
        "windows_total": len(frame),
        "windows_usable": len(usable),
        "windows_transition_excluded": int(len(frame) - len(usable)),
        "windows_anomalous": int(usable["is_anomaly"].sum()),
        "windows_normal": int((usable["label"] == "normal").sum()),
        # Windows overlap (stride < length); this is roughly how many independent ones that is.
        "independent_windows_equivalent": round(
            len(usable) * wc.stride_seconds / wc.length_seconds
        ),
        "by_label": {str(k): int(v) for k, v in sorted(by_label.items())},
        "by_split": by_split,
        "episodes": int(frame["episode_id"].nunique()),
        "series": len(series),
        "log_lines": len(logs),
        "log_lines_by_label": {
            str(k): int(v) for k, v in sorted(logs.groupby("label").size().items())
        }
        if len(logs)
        else {},
        "window_seconds": wc.length_seconds,
        "stride_seconds": wc.stride_seconds,
    }


def write_outputs(
    built: dict[str, Any],
    logs: pd.DataFrame,
    summary: dict[str, Any],
    out: Path,
    cfg: DatasetConfig,
) -> None:
    out.mkdir(parents=True, exist_ok=True)
    built["frame"].to_parquet(out / "windows.parquet", index=False)
    np.save(out / "sequences.npy", built["sequences"])
    np.save(out / "sequence_mask.npy", built["mask"])
    (out / "sequence_index.json").write_text(
        json.dumps(
            {
                "series": built["series"],
                "step_seconds": cfg.step_seconds,
                "shape": list(built["sequences"].shape),
            },
            indent=2,
        )
        + "\n"
    )
    logs.to_parquet(out / "logs.parquet", index=False)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")


def run(
    raw_dir: Path = RAW_DIR, out_dir: Path = PROCESSED_DIR, cfg: DatasetConfig | None = None
) -> dict[str, Any]:
    cfg = cfg or load_config()
    episodes = load_episodes(raw_dir)
    if not episodes:
        raise SystemExit(f"no complete episodes in {raw_dir}")
    built = build_windows(cfg, episodes)
    logs = build_logs(cfg, episodes)
    summary = summarize(built["frame"], logs, built["series"], cfg)
    write_outputs(built, logs, summary, out_dir, cfg)
    return summary


if __name__ == "__main__":
    print(json.dumps(run(), indent=2, sort_keys=True))
