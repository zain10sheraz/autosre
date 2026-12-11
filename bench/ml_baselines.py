"""The no-LLM baselines, computed deterministically from the recorded episodes.

    uv run python -m bench.ml_baselines      # -> bench/results/ml_only.json, detection.json

* ML-only RCA: the Day 7 ranker's top service for each incident scenario, no language model.
* Detection: the registered Day 6 detector scans each episode in 10 s steps from the injection
  (time to detect) and scans the healthy episodes (false alarms).
"""

from __future__ import annotations

import json
import os
import statistics as st
from pathlib import Path

import numpy as np

from agents.tools.backends import DeployLog, RankBackend
from bench.replay import ReplayProm
from bench.runner import RESULTS
from bench.scenario import ROOT, Scenario, load_scenarios
from ml.dataset.config import load_config as load_dataset_config
from ml.rca.config import load_config as load_rca_config

STEPS, STEP_S = 12, 5
SCAN_S = 10


def window(prom: ReplayProm, names: list[str], t: float) -> np.ndarray:
    """(12, series) ending at t, holding the last value over gaps (as the live API does)."""
    grid = t - STEP_S * np.arange(STEPS - 1, -1, -1, dtype=float)
    out = np.zeros((STEPS, len(names)), dtype=np.float32)
    for j, name in enumerate(names):
        if name not in prom.series:
            continue
        ts, vals = prom.series[name]
        idx = np.clip(np.searchsorted(ts, grid, side="right") - 1, 0, len(ts) - 1)
        out[:, j] = vals[idx]
    return np.nan_to_num(out)


def ml_only(
    scenarios: list[Scenario] | None = None,
    *,
    model_path: Path = ROOT / "data/processed/rca_model.json",
    deploy_log: Path = ROOT / "chaos/workdir/deploys.jsonl",
    episodes_dir: Path | None = None,
) -> dict[str, object]:
    """Rank the culprit for each incident scenario with the ranker alone (no LLM)."""
    cfg = load_dataset_config()
    backend = RankBackend.load(model_path, load_rca_config(), cfg)
    deploys = DeployLog(deploy_log)
    ranks: list[tuple[str, int]] = []
    for s in scenarios if scenarios is not None else load_scenarios():
        if s.kind != "incident":
            continue
        ep = episodes_dir / s.episode if episodes_dir else s.episode_dir
        prom = ReplayProm(ep, cfg, s.as_of)
        order = [c.service for c in backend.rank(prom, deploys, s.as_of)]
        pos = order.index(s.service) + 1 if s.service in order else len(order) + 1
        ranks.append((s.id, pos))
    held = [r for r in ranks if r[0].split("@")[0].endswith("-03")]  # episode 3 = test split
    n = len(ranks)
    return {
        "n": n,
        "top1": [sum(p == 1 for _, p in ranks), n],
        "top2": [sum(p <= 2 for _, p in ranks), n],
        "mrr": sum(1 / p for _, p in ranks) / n,
        "held_out_top1": [sum(p == 1 for _, p in held), len(held)],
        "ranks": dict(ranks),
    }


def detection() -> dict[str, object]:
    from ml.serve.app import load_detector

    uri = os.environ.get("MLFLOW_TRACKING_URI", f"sqlite:///{ROOT / 'mlflow.db'}")
    det = load_detector(uri, "autosre-detector")
    cfg = load_dataset_config()
    ttds: list[float] = []
    incidents = 0
    healthy_total = healthy_flagged = 0
    for ep in sorted((ROOT / "data" / "raw").iterdir()):
        meta = json.loads((ep / "meta.json").read_text())
        prom = ReplayProm(ep, cfg, cap=float(meta["t_end"]))

        def flagged(t: float, prom: ReplayProm = prom) -> bool:
            return det.score_fn(window(prom, det.series, t), STEP_S) > det.threshold

        if ep.name.startswith("normal"):
            t = float(meta["t_start"]) + 60  # first full window
            while t <= float(meta["t_end"]):
                healthy_total += 1
                healthy_flagged += flagged(t)
                t += SCAN_S
            continue
        incidents += 1
        inj = float(meta["injected_at"])
        t = inj
        while t <= float(meta["reverted_at"]):
            if flagged(t):
                ttds.append(round(t - inj, 1))
                break
            t += SCAN_S
    return {
        "detector": det.name,
        "n": incidents,
        "detected": len(ttds),
        "median_ttd_s": round(st.median(ttds), 1) if ttds else None,
        "ttd_s": ttds,
        "healthy_windows": healthy_total,
        "false_alarm_windows": healthy_flagged,
    }


def main() -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "ml_only.json").write_text(json.dumps(ml_only(), indent=1))
    print("wrote ml_only.json")
    (RESULTS / "detection.json").write_text(json.dumps(detection(), indent=1))
    print("wrote detection.json")


if __name__ == "__main__":
    main()
