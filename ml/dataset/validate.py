"""Sanity-check the dataset: does each injected fault actually show up in its metrics?

For every chaos episode we compare each series during the fault with the same series before
it (a z-score in baseline standard deviations). A label is only trustworthy if at least one of
the metrics that should react to that failure type shifted. Episodes where nothing moved
(a fault that did not take effect, or a mislabelled run) are reported.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from .config import RAW_DIR, DatasetConfig, load_config

EPS = 1e-9


@dataclass
class EpisodeCheck:
    episode_id: str
    failure_type: str
    z_scores: dict[str, float] = field(default_factory=dict)
    expected_hit: str | None = None  # the expected series with the largest shift, if >= min_z
    top: list[tuple[str, float]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.expected_hit is not None


def zero_fill_missing(metrics: pd.DataFrame, zero_metrics: set[str]) -> pd.DataFrame:
    """Series of `absent: zero` metrics (e.g. an error ratio) only exist once they are non-zero.

    Give them an explicit 0 at every timestamp they are missing, so a baseline of "no errors"
    is a real baseline rather than an empty one.
    """
    grid = np.sort(metrics["ts"].unique())
    parts = [metrics]
    for name, grp in metrics.groupby("series"):
        if str(name).split("|")[0] not in zero_metrics:
            continue
        missing = np.setdiff1d(grid, grp["ts"].to_numpy())
        if len(missing):
            parts.append(pd.DataFrame({"series": name, "ts": missing, "value": 0.0}))
    return pd.concat(parts, ignore_index=True)


def shift_z_scores(
    metrics: pd.DataFrame, injected_at: float, reverted_at: float, warmup: float
) -> dict[str, float]:
    """|mean(fault) - mean(baseline)| / std(baseline), per series; NaN-aware.

    A flat baseline (std 0) uses a small floor relative to its level so that a jump from a
    constant is large but finite.
    """
    out: dict[str, float] = {}
    for name, grp in metrics.groupby("series"):
        base = grp.loc[grp["ts"] < injected_at, "value"].dropna().to_numpy()
        fault = (
            grp.loc[(grp["ts"] >= injected_at + warmup) & (grp["ts"] <= reverted_at), "value"]
            .dropna()
            .to_numpy()
        )
        if len(base) < 3 or len(fault) < 2:
            continue
        floor = max(float(np.std(base)), 1e-3 * abs(float(np.mean(base))), 1e-6)
        out[str(name)] = abs(float(np.mean(fault)) - float(np.mean(base))) / (floor + EPS)
    return out


def check_episode(
    cfg: DatasetConfig,
    episode_id: str,
    failure_type: str,
    metrics: pd.DataFrame,
    meta: dict[str, float],
) -> EpisodeCheck:
    zero = {m.name for m in cfg.metrics if m.absent == "zero"}
    z = shift_z_scores(
        zero_fill_missing(metrics, zero),
        meta["injected_at"],
        meta["reverted_at"],
        cfg.validation.warmup_seconds,
    )
    expected = {s: z[s] for s in cfg.expected_signals.get(failure_type, []) if s in z}
    hit = max(expected, key=lambda s: expected[s], default=None)
    if hit is not None and expected[hit] < cfg.validation.min_z:
        hit = None
    top = sorted(z.items(), key=lambda kv: kv[1], reverse=True)[:3]
    return EpisodeCheck(episode_id, failure_type, z, hit, top)


def validate_raw(raw_dir: Path = RAW_DIR, cfg: DatasetConfig | None = None) -> list[EpisodeCheck]:
    cfg = cfg or load_config()
    checks: list[EpisodeCheck] = []
    for meta_path in sorted(raw_dir.glob("*/meta.json")):
        meta = json.loads(meta_path.read_text())
        if meta.get("status") != "complete" or meta["episode"]["kind"] != "chaos":
            continue
        metrics = pd.read_parquet(meta_path.parent / "metrics.parquet")
        ep = meta["episode"]
        checks.append(check_episode(cfg, ep["id"], ep["failure_type"], metrics, meta))
    return checks


def render(checks: list[EpisodeCheck], cfg: DatasetConfig) -> str:
    lines = [f"{'episode':26} {'ok':3} {'strongest expected signal':38} top shifts"]
    for c in checks:
        top = ", ".join(f"{n} ({z:.0f} sd)" for n, z in c.top)
        hit = (
            f"{c.expected_hit} ({c.z_scores[c.expected_hit]:.0f} sd)" if c.expected_hit else "NONE"
        )
        lines.append(f"{c.episode_id:26} {'yes' if c.ok else 'NO':3} {hit:38} {top}")
    bad = [c.episode_id for c in checks if not c.ok]
    lines.append(
        f"{len(checks) - len(bad)}/{len(checks)} chaos episodes show their expected signal "
        f"(>= {cfg.validation.min_z} sd)"
    )
    if bad:
        lines.append("no visible effect: " + ", ".join(bad))
    return "\n".join(lines)
