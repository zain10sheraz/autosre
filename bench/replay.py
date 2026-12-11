"""Replay a recorded episode through the same interfaces the live stack exposes.

`ReplayProm` and `ReplayLoki` answer the exact PromQL / LogQL the agent tools send, from the
files the Day 5 collector saved, so the agents run unchanged. Nothing after `cap` is ever
returned: the replay cannot leak the future.
"""

from __future__ import annotations

import gzip
import json
import math
import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from agents.tools.builtin import METRICS
from ml.dataset.config import DatasetConfig
from ml.dataset.sources import LogLine, Series

SELECTOR = re.compile(r'\{(service|job)(=~?)"([^"]*)"\}')

# agent tool metric -> dataset metric (the same Prometheus expression, recorded under this name)
TOOL_TO_DATASET = {
    "error_ratio": "err_ratio",
    "request_rate": "req_rate",
    "latency_p95_s": "p95",
    "in_flight": "in_flight",
    "memory_mb": "rss_mb",
    "cpu_cores": "cpu",
    "uptime_s": "uptime_s",
    "up": "up",
    "db_pool_utilisation": "pool_util",
    "downstream_error_ratio": "edge_err",
    "downstream_p95_s": "edge_p95",
}


def normalise(expr: str) -> tuple[str, str | None]:
    """(expression without service/job selectors, the single service asked for, if any)."""
    only: str | None = None
    for m in SELECTOR.finditer(expr):
        if m.group(2) == "=":
            only = m.group(3)
    stripped = SELECTOR.sub("", expr)
    return re.sub(r"\s+", " ", stripped).strip(), only


class ReplayProm:
    """PromClient look-alike over `metrics.parquet` of one episode."""

    def __init__(self, episode_dir: Path, cfg: DatasetConfig, cap: float) -> None:
        self.cap = cap
        self.cfg = cfg
        frame = pd.read_parquet(episode_dir / "metrics.parquet")
        frame = frame[frame["ts"] <= cap + 1e-6]  # the future never enters memory
        self.series: dict[str, tuple[np.ndarray[Any, Any], np.ndarray[Any, Any]]] = {}
        for name, g in frame.groupby("series"):
            g = g.sort_values("ts")
            self.series[str(name)] = (g["ts"].to_numpy(float), g["value"].to_numpy(float))
        self.by = {m.name: m.by for m in cfg.metrics}
        self.expr_to_metric: dict[str, str] = {}
        for m in cfg.metrics:
            self.expr_to_metric[normalise(m.expr)[0]] = m.name
        for tool, dataset in TOOL_TO_DATASET.items():
            self.expr_to_metric[normalise(METRICS[tool][0])[0]] = dataset

    def resolve(self, expr: str) -> tuple[str, str | None] | None:
        norm, only = normalise(expr)
        metric = self.expr_to_metric.get(norm)
        return (metric, only) if metric else None

    def query_range(self, expr: str, start: float, end: float, step: int) -> list[Series]:
        found = self.resolve(expr)
        if found is None:
            return []
        metric, only = found
        end = min(end, self.cap)
        grid = np.arange(start, end + 1e-6, step, dtype=float)
        out: list[Series] = []
        for name, (ts, vals) in sorted(self.series.items()):
            head, *rest = name.split("|")
            if head != metric:
                continue
            labels = dict(zip(self.by[metric], rest, strict=False))
            if only and only not in (labels.get("service"), labels.get("job")):
                continue
            idx = np.searchsorted(ts, grid, side="right") - 1
            pts: list[tuple[float, float]] = []
            for t, i in zip(grid, idx, strict=True):
                ok = i >= 0 and t - ts[i] <= max(step, self.cfg.step_seconds) + 1e-6
                pts.append((float(t), float(vals[i]) if ok else math.nan))
            if any(not math.isnan(v) for _, v in pts):
                out.append(Series(labels, pts))
        return out

    def instant(self, expr: str) -> float | None:
        s = self.query_range(expr, self.cap - 5, self.cap, 5)
        return s[0].points[-1][1] if s else None


class ReplayLoki:
    """LokiClient look-alike over `logs.jsonl.gz` of one episode."""

    SERVICE = re.compile(r'service(=~?)"([^"]*)"')
    CONTAINS = re.compile(r'\|=\s*"((?:[^"\\]|\\.)*)"')

    def __init__(self, episode_dir: Path, cap: float) -> None:
        self.cap_ns = int(cap * 1e9)
        self.lines: list[LogLine] = []
        with gzip.open(episode_dir / "logs.jsonl.gz", "rt") as fh:
            for raw in fh:
                d = json.loads(raw)
                if d["ts_ns"] <= self.cap_ns:
                    self.lines.append(LogLine(d["ts_ns"], d["service"], d["level"], d["line"]))
        self.lines.sort(key=lambda x: x.ts_ns)

    def query_range(
        self, query: str, start_s: float, end_s: float, limit: int = 5000
    ) -> list[LogLine]:
        m = self.SERVICE.search(query)
        allowed: set[str] | None = None
        if m:
            allowed = set(m.group(2).split("|")) if m.group(1) == "=~" else {m.group(2)}
        needle = None
        if c := self.CONTAINS.search(query):
            needle = c.group(1).replace('\\"', '"').replace("\\\\", "\\")
        lo, hi = int(start_s * 1e9), min(int(end_s * 1e9), self.cap_ns)
        out = [
            ln
            for ln in self.lines
            if lo <= ln.ts_ns <= hi
            and (allowed is None or ln.service in allowed)
            and (needle is None or needle in ln.line)
        ]
        return out[:limit]


class ReplayConfig:
    """`get_service_config`: the deploy-time overrides in effect at the incident."""

    def __init__(self, env: dict[str, str]) -> None:
        self.env = env

    def read(self) -> dict[str, str]:
        return dict(self.env)
