"""Tune, evaluate and save the root-cause ranker; log to MLflow.

    uv run python -m ml.rca.run

Protocol. Ranking is evaluated on the anomalous windows of the 18 chaos episodes (the detector
has already said "something is wrong"; the ranker says where). Parameters are chosen on TRAINING
episodes only, then scored on the held-out TEST episodes. Because 6 test episodes is a small
sample, we also report leave-one-episode-out cross-validation over all 18 (parameters re-chosen
on the other 17 each time). Metrics are macro-averaged per episode so a long episode does not
outweigh a short one.
"""

from __future__ import annotations

import itertools
import json
import logging
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import mlflow
import numpy as np
import numpy.typing as npt
import pandas as pd

from ml.dataset.config import load_config as dataset_config
from ml.detection.data import load_windows
from ml.rca.changes import ChangeEvent, change_strength, decoy_events, load_episode_changes
from ml.rca.config import RcaConfig, load_config
from ml.rca.evidence import Baseline, owner_columns, service_scores
from ml.rca.graph import build_graph
from ml.rca.ranker import Params, Ranker, propagate

ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "docs" / "results" / "rca.md"
MODEL_PATH = "data/processed/rca_model.json"
log = logging.getLogger("ml.rca")

Array = npt.NDArray[np.float64]


@dataclass
class Variant:
    name: str
    combos: list[Params]
    changes: str | None  # None, "clean" or "decoys"


def true_ranks(scores: Array, truth: npt.NDArray[np.intp]) -> npt.NDArray[np.intp]:
    """1-based rank of the true service per window; ties are counted AGAINST us (no free luck)."""
    own = scores[np.arange(len(scores)), truth][:, None]
    rival = (scores >= own).sum(axis=1) - 1
    return np.asarray(rival + 1, dtype=np.intp)


def macro(
    ranks: npt.NDArray[np.intp], episodes: npt.NDArray[np.str_], keep: npt.NDArray[np.bool_]
) -> dict[str, float]:
    """Per-episode mean of top-1 / top-2 / reciprocal rank, averaged over episodes."""
    frame = pd.DataFrame(
        {
            "ep": episodes[keep],
            "top1": ranks[keep] <= 1,
            "top2": ranks[keep] <= 2,
            "mrr": 1.0 / ranks[keep],
        }
    )
    per = frame.groupby("ep").mean()
    return {k: float(per[k].mean()) for k in ("top1", "top2", "mrr")} | {
        "episodes": float(len(per))
    }


def pick(
    ranks: npt.NDArray[np.intp], episodes: npt.NDArray[np.str_], keep: npt.NDArray[np.bool_]
) -> int:
    """Best combo on `keep` windows by (top-1, MRR); ties go to the earlier (simpler) combo."""
    best, best_key = 0, (-1.0, -1.0)
    for i in range(len(ranks)):
        m = macro(ranks[i], episodes, keep)
        key = (round(m["top1"], 9), round(m["mrr"], 9))
        if key > best_key:
            best, best_key = i, key
    return best


def build_variants(cfg: RcaConfig) -> list[Variant]:
    t = cfg.tuning
    k_only = [Params(k, t.tau[0], t.retain[0], 0.0, use_graph=False) for k in t.top_k]
    graph = [Params(k, tau, r, 0.0) for k, tau, r in itertools.product(t.top_k, t.tau, t.retain)]
    full = [
        Params(k, tau, r, b)
        for k, tau, r, b in itertools.product(t.top_k, t.tau, t.retain, t.boost)
    ]
    return [
        Variant("max_anomaly (no graph)", k_only, None),
        Variant("graph propagation", graph, None),
        Variant("graph + changes", full, "clean"),
        Variant("graph + changes (decoy deploys)", full, "decoys"),
    ]


def run() -> dict[str, Any]:
    cfg = load_config()
    data_dir = ROOT / cfg.data_dir
    data = load_windows(data_dir, dataset_config().step_seconds)
    split = data.meta["split"].to_numpy()
    baseline = Baseline.fit(
        data.take((split == "train") & ~data.y).sequences, data.series, cfg.anomaly
    )
    logs = pd.read_parquet(data_dir / "logs.parquet", columns=["service", "msg", "split"])
    graph = build_graph(logs[logs["split"] == "train"])
    services = sorted(graph.nodes)
    log.info("graph edges: %s", [(u, v, d["calls"]) for u, v, d in graph.edges(data=True)])

    win = data.take(data.y & data.meta["root_service"].notna().to_numpy())
    eps = win.groups
    is_train = win.meta["split"].to_numpy() == "train"
    truth = np.array([services.index(s) for s in win.meta["root_service"]], dtype=np.intp)
    z = baseline.zscores(win.sequences)
    cols = owner_columns(data.series, services)
    log.info("evaluating %d anomalous windows from %d episodes", len(win), len(set(eps)))

    # Change evidence per window (real events only, and real + random decoy deploys).
    ch = cfg.changes
    by_episode = {e: load_episode_changes(ROOT / cfg.raw_dir, e) for e in set(eps)}
    strengths: dict[str, Array] = {"clean": np.zeros((len(win), len(services)))}
    strengths["decoys"] = strengths["clean"].copy()
    for i, (ep, t_end, wid) in enumerate(
        zip(eps, win.meta["t_end"], win.meta["window_id"], strict=True)
    ):
        real = by_episode[str(ep)]
        rng = np.random.default_rng([cfg.seed, zlib.crc32(str(wid).encode())])
        fake: list[ChangeEvent] = decoy_events(
            rng, services, float(t_end), ch.lookback_seconds, cfg.decoys.per_window
        )
        for j, s in enumerate(services):
            strengths["clean"][i, j] = change_strength(
                real, s, float(t_end), ch.lookback_seconds, ch.decay_seconds
            )
            strengths["decoys"][i, j] = change_strength(
                real + fake, s, float(t_end), ch.lookback_seconds, ch.decay_seconds
            )

    anomaly_cache: dict[tuple[int, float], Array] = {}
    pr_cache: dict[tuple[int, float, float], Array] = {}

    def base_scores(p: Params) -> Array:
        key = (p.top_k, p.tau)
        if key not in anomaly_cache:
            anomaly_cache[key] = service_scores(z, cols, services, p.top_k, p.tau)
        a = anomaly_cache[key]
        if not p.use_graph:
            return a
        pkey = (p.top_k, p.tau, p.retain)
        if pkey not in pr_cache:
            rows = [
                propagate(
                    {s: float(a[i, j]) for j, s in enumerate(services)},
                    graph,
                    p.retain,
                    cfg.propagation.epsilon,
                    cfg.propagation.alpha,
                )
                for i in range(len(a))
            ]
            pr_cache[pkey] = np.array([[r[s] for s in services] for r in rows])
        return pr_cache[pkey]

    variants = build_variants(cfg)
    ranks: dict[str, npt.NDArray[np.intp]] = {}
    for v in variants:
        rows = []
        for p in v.combos:
            s = base_scores(p)
            if v.changes:
                s = s * (1.0 + p.boost * strengths[v.changes])
            rows.append(true_ranks(s, truth))
        ranks[v.name] = np.stack(rows)
        log.info("%-34s %d parameter sets scored", v.name, len(v.combos))

    n = len(services)
    chance = {
        "top1": 1 / n,
        "top2": min(1.0, 2 / n),
        "mrr": float(np.mean([1 / r for r in range(1, n + 1)])),
    }
    results: dict[str, Any] = {"random (chance)": {"test": chance, "loeo": chance, "params": None}}
    test_mask = ~is_train
    chaos_eps = sorted(set(eps))
    chosen: dict[str, Params] = {}
    loeo_ranks: dict[str, npt.NDArray[np.intp]] = {}
    for v in variants:
        r = ranks[v.name]
        best = pick(r, eps, is_train)
        chosen[v.name] = v.combos[best]
        test = macro(r[best], eps, test_mask)
        # leave-one-episode-out: choose on the other 17 episodes, score the held-out one
        held = np.zeros(len(win), dtype=np.intp)
        for ep in chaos_eps:
            out = eps == ep
            held[out] = r[pick(r, eps, ~out)][out]
        loeo_ranks[v.name] = held
        results[v.name] = {
            "test": test,
            "loeo": macro(held, eps, np.ones(len(win), dtype=bool)),
            "params": chosen[v.name].__dict__,
        }

    by_type = {
        name: {
            str(t): float((held[win.meta["label"].to_numpy() == t] <= 1).mean())
            for t in sorted(set(win.meta["label"]))
        }
        for name, held in loeo_ranks.items()
    }
    ranker = Ranker(baseline, graph, services, chosen["graph + changes"], cfg)
    return {
        "results": results,
        "by_type_loeo_top1": by_type,
        "services": services,
        "windows": len(win),
        "episodes": len(chaos_eps),
        "test_episodes": len({e for e, t in zip(eps, test_mask, strict=True) if t}),
        "ranker": ranker.to_json(),
    }


def markdown(out: dict[str, Any]) -> str:
    rows = [
        "| method | test top-1 | test top-2 | test MRR | LOEO top-1 | LOEO top-2 | LOEO MRR |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name, r in out["results"].items():
        t, c = r["test"], r["loeo"]
        rows.append(
            f"| {name} | {t['top1']:.2f} | {t['top2']:.2f} | {t['mrr']:.2f} | "
            f"{c['top1']:.2f} | {c['top2']:.2f} | {c['mrr']:.2f} |"
        )
    types = sorted(next(iter(out["by_type_loeo_top1"].values())))
    rows += ["", "Leave-one-episode-out top-1 by failure type (share of windows):", ""]
    rows += ["| method | " + " | ".join(types) + " |", "| --- |" + " --- |" * len(types)]
    for name, d in out["by_type_loeo_top1"].items():
        rows.append(f"| {name} | " + " | ".join(f"{d[t]:.2f}" for t in types) + " |")
    n = len(out["services"])
    head = (
        "# Root-cause ranking results\n\n"
        f"{out['windows']} anomalous windows from {out['episodes']} chaos episodes; "
        f"candidates are the {n} services {out['services']}. **Top-{n} is trivially 100%**, "
        "so we report top-1, top-2 and MRR (mean reciprocal rank). "
        "Ties count against the ranker.\n\n"
        f"*test* = the {out['test_episodes']} held-out episodes, parameters tuned on the other "
        f"{out['episodes'] - out['test_episodes']}. *LOEO* = leave-one-episode-out over all "
        f"{out['episodes']} episodes (parameters re-tuned each time). Metrics are macro-averaged "
        "per episode. With so few episodes, treat differences under ~0.15 as noise.\n\n"
        "The *decoy deploys* row adds two random unrelated deploys per window: in this dataset "
        "every fault coincides with a deploy, so change correlation alone would look better than "
        "it will in production.\n\n"
    )
    return head + "\n".join(rows) + "\n"


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    out = run()
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(markdown(out))
    (REPORT.parent / "rca.json").write_text(
        json.dumps({k: v for k, v in out.items() if k != "ranker"}, indent=2) + "\n"
    )
    (ROOT / MODEL_PATH).write_text(json.dumps(out["ranker"]))

    mlflow.set_tracking_uri(f"sqlite:///{ROOT / 'mlflow.db'}")
    mlflow.set_experiment("autosre-rca")
    with mlflow.start_run(run_name="rca-ranker"):
        mlflow.log_params({f"best.{k}": v for k, v in out["ranker"]["params"].items()})
        for name, r in out["results"].items():
            tag = name.split(" (")[0].replace(" ", "_").replace("+", "plus")
            for split in ("test", "loeo"):
                mlflow.log_metrics({f"{tag}.{split}.{k}": v for k, v in r[split].items()})
        mlflow.log_artifact(str(ROOT / MODEL_PATH))
        mlflow.log_artifact(str(REPORT))
    print(markdown(out))


if __name__ == "__main__":
    main()
