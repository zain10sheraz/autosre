"""Root-cause ranking: anomaly propagation over the dependency graph + change correlation.

Idea. When `payments` breaks, `orders` (its caller) also shows errors and latency, so ranking
by raw anomaly blames the symptom. Symptoms flow UP the call graph (callee -> caller), so blame
should flow DOWN (caller -> callee) toward the service that is anomalous but whose own
dependencies look healthy. We run personalised PageRank on the caller -> callee graph:

  * random-walk start probability  = each service's own anomaly (where the evidence is);
  * edge u -> v weight             = epsilon + anomaly(v)  (anomalous dependencies attract blame);
  * self-loop weight on u          = retain * anomaly(u)   (an anomalous service with healthy
                                                           dependencies keeps its blame).

Mass accumulates on anomalous services that are not explained by a dependency. A recent deploy
or config change on a service then multiplies its score: score *= 1 + boost * change_strength.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import networkx as nx
import numpy as np
import numpy.typing as npt

from ml.rca.changes import ChangeEvent, change_strength
from ml.rca.config import RcaConfig
from ml.rca.evidence import Baseline, owner_columns, service_scores

Array = npt.NDArray[np.float64]


@dataclass(frozen=True)
class Params:
    top_k: int
    tau: float
    retain: float
    boost: float
    use_graph: bool = True


def propagate(
    anomaly: dict[str, float], graph: nx.DiGraph, retain: float, epsilon: float, alpha: float
) -> dict[str, float]:
    g = nx.DiGraph()
    g.add_nodes_from(graph.nodes)
    for u, v in graph.edges:
        g.add_edge(u, v, weight=epsilon + anomaly[v])
    for u in graph.nodes:
        g.add_edge(u, u, weight=retain * anomaly[u] + 1e-9)
    start = {n: anomaly[n] + 1e-9 for n in graph.nodes}
    return {str(k): float(v) for k, v in nx.pagerank(g, alpha=alpha, personalization=start).items()}


def combine(
    anomaly: Array,
    services: list[str],
    graph: nx.DiGraph,
    params: Params,
    cfg: RcaConfig,
    change: Array | None,
) -> Array:
    """Final score per service for ONE window (anomaly and change are length-|services|)."""
    if params.use_graph:
        a = {s: float(anomaly[i]) for i, s in enumerate(services)}
        pr = propagate(a, graph, params.retain, cfg.propagation.epsilon, cfg.propagation.alpha)
        base = np.array([pr[s] for s in services])
    else:
        base = anomaly.copy()
    if change is not None:
        base = base * (1.0 + params.boost * change)
    return np.asarray(base)


@dataclass
class Candidate:
    service: str
    score: float
    anomaly: float
    change_strength: float
    top_series: list[tuple[str, float]]  # most anomalous series of this service: (name, |z|)
    recent_changes: list[ChangeEvent]


class Ranker:
    """A fitted ranker: healthy baseline + dependency graph + tuned parameters."""

    def __init__(
        self,
        baseline: Baseline,
        graph: nx.DiGraph,
        services: list[str],
        params: Params,
        cfg: RcaConfig,
    ) -> None:
        self.baseline = baseline
        self.graph = graph
        self.services = services
        self.params = params
        self.cfg = cfg
        self.cols = owner_columns(baseline.series, services)

    def rank(
        self,
        sequences: npt.NDArray[np.float32],
        t_end: float,
        changes: list[ChangeEvent] | None = None,
    ) -> list[Candidate]:
        """Rank services for one window; `sequences` is (steps, series) or (1, steps, series)."""
        seq = sequences if sequences.ndim == 3 else sequences[None]
        z = self.baseline.zscores(seq)
        a = service_scores(z, self.cols, self.services, self.params.top_k, self.params.tau)[0]
        events = changes or []
        ch = self.cfg.changes
        strength = np.array(
            [
                change_strength(events, s, t_end, ch.lookback_seconds, ch.decay_seconds)
                for s in self.services
            ]
        )
        scores = combine(a, self.services, self.graph, self.params, self.cfg, strength)
        out: list[Candidate] = []
        for i, svc in enumerate(self.services):
            top = sorted(
                ((self.baseline.series[j], float(z[0, j])) for j in self.cols[svc]),
                key=lambda x: -x[1],
            )
            out.append(
                Candidate(
                    service=svc,
                    score=float(scores[i]),
                    anomaly=float(a[i]),
                    change_strength=float(strength[i]),
                    top_series=top[:3],
                    recent_changes=[
                        e
                        for e in events
                        if e.service == svc and 0 <= t_end - e.ts <= ch.lookback_seconds
                    ],
                )
            )
        return sorted(out, key=lambda c: -c.score)

    def to_json(self) -> dict[str, Any]:
        return {
            "services": self.services,
            "series": self.baseline.series,
            "baseline_mean": self.baseline.mean.tolist(),
            "baseline_std": self.baseline.std.tolist(),
            "z_clip": self.baseline.z_clip,
            "edges": [[u, v, d.get("calls", 0)] for u, v, d in self.graph.edges(data=True)],
            "params": asdict(self.params),
        }

    @classmethod
    def from_json(cls, doc: dict[str, Any], cfg: RcaConfig) -> Ranker:
        graph = nx.DiGraph()
        graph.add_nodes_from(doc["services"])
        for u, v, calls in doc["edges"]:
            graph.add_edge(u, v, calls=calls)
        baseline = Baseline(
            series=doc["series"],
            mean=np.array(doc["baseline_mean"]),
            std=np.array(doc["baseline_std"]),
            z_clip=float(doc["z_clip"]),
        )
        return cls(baseline, graph, list(doc["services"]), Params(**doc["params"]), cfg)
