"""Log template mining (Drain3) and a "never seen in healthy traffic" detector.

Drain3 groups raw log lines into templates ("HTTP Request: POST <*> ..."), turning 240k lines
into a few dozen patterns. A window that contains lines whose template never appears in healthy
logs (a new traceback, a new error message) is a strong, cheap anomaly signal, and the templates
are also what the Investigator agent will read instead of raw logs.
"""

from __future__ import annotations

from collections.abc import Iterable

import numpy as np
import numpy.typing as npt
import pandas as pd
from drain3 import TemplateMiner
from drain3.masking import MaskingInstruction
from drain3.template_miner_config import TemplateMinerConfig

from ml.detection.config import LogPatternCfg
from ml.detection.data import WindowData

UNKNOWN = -1

_MASKS = [
    (r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b", "UUID"),
    (r"\b[0-9a-fA-F]{16,}\b", "HEX"),
    (r"\b\d+(?:\.\d+)?\b", "NUM"),
]


def normalize(row: pd.Series) -> str:
    """One comparable string per log line: service, severity, message, and request route/status."""
    if row["is_json"]:
        parts = [row["service"], row["level"], row["msg"], row["route"], row["status"]]
    else:
        parts = [row["service"], row["level"], str(row["line"]).strip()]
    return " ".join(str(p) for p in parts if p is not None and str(p) != "nan")


def make_miner(cfg: LogPatternCfg) -> TemplateMiner:
    config = TemplateMinerConfig()
    config.drain_sim_th = cfg.sim_th
    config.drain_depth = cfg.depth
    config.profiling_enabled = False
    config.masking_instructions = [MaskingInstruction(p, n) for p, n in _MASKS]
    return TemplateMiner(persistence_handler=None, config=config)


class TemplateIndex:
    """Maps every log line to a template id (or UNKNOWN if no mined template matches)."""

    def __init__(self, cfg: LogPatternCfg) -> None:
        self.miner = make_miner(cfg)
        self._ids: dict[str, int] = {}

    def fit(self, texts: Iterable[str]) -> None:
        """Mine templates from `texts` (unsupervised, so it may include faulty training lines)."""
        for text in dict.fromkeys(texts):  # unique, in first-seen order: Drain is order-dependent
            self.miner.add_log_message(text)

    def assign(self, text: str) -> int:
        if text not in self._ids:
            # Read-only lookup: add_log_message() would mutate the miner (and create templates
            # for exactly the lines we want to call unknown). Masking happens inside
            # add_log_message(), so apply it by hand to match what was mined.
            masked = self.miner.masker.mask(text).strip()
            drain = self.miner.drain
            cluster = drain.tree_search(drain.root_node, masked.split())
            self._ids[text] = UNKNOWN if cluster is None else int(cluster.cluster_id)
        return self._ids[text]

    def template(self, template_id: int) -> str:
        cluster = self.miner.drain.id_to_cluster.get(template_id)
        return "<unknown>" if cluster is None else str(cluster.get_template())


class LogPatternDetector:
    """Scores a window by how many of its log lines have a template not seen in healthy logs."""

    name = "log_patterns"

    def __init__(self, logs: pd.DataFrame, cfg: LogPatternCfg, train_split: str = "train") -> None:
        self.cfg = cfg
        self.index = TemplateIndex(cfg)
        texts = logs.apply(normalize, axis=1)
        self.index.fit(texts[logs["split"] == train_split])
        tids = np.array([self.index.assign(t) for t in texts], dtype=np.int64)
        self._by_episode: dict[str, tuple[npt.NDArray[np.float64], npt.NDArray[np.int64]]] = {}
        order = logs.assign(tid=tids).sort_values(["episode_id", "ts"], kind="stable")
        for episode, grp in order.groupby("episode_id"):
            self._by_episode[str(episode)] = (grp["ts"].to_numpy(), grp["tid"].to_numpy())
        self.known: set[int] = set()

    def _window_templates(self, meta: pd.DataFrame) -> list[npt.NDArray[np.int64]]:
        out: list[npt.NDArray[np.int64]] = []
        for episode, t0, t1 in zip(meta["episode_id"], meta["t_start"], meta["t_end"], strict=True):
            ts, tids = self._by_episode.get(str(episode), (np.empty(0), np.empty(0, np.int64)))
            lo, hi = np.searchsorted(ts, [t0, t1], side="left")
            out.append(tids[lo:hi])
        return out

    def fit(self, train: WindowData) -> None:
        counts: dict[int, int] = {}
        for tids in self._window_templates(train.meta):
            for tid, n in zip(*np.unique(tids, return_counts=True), strict=True):
                counts[int(tid)] = counts.get(int(tid), 0) + int(n)
        self.known = {t for t, n in counts.items() if t != UNKNOWN and n >= self.cfg.min_count}

    def score(self, data: WindowData) -> npt.NDArray[np.float64]:
        return np.array(
            [
                float(sum(1 for t in tids if int(t) not in self.known))
                for tids in self._window_templates(data.meta)
            ],
            dtype=np.float64,
        )
