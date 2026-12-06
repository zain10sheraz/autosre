"""Which episodes to record, in what order, and which split each belongs to."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from chaos.config import ChaosConfig

from .config import DatasetConfig


class Episode(BaseModel):
    id: str
    kind: Literal["chaos", "normal"]
    failure_type: str | None
    index: int  # 1-based, per failure type (chaos) or among normal episodes
    users: int
    split: str


def plan_episodes(cfg: DatasetConfig, chaos: ChaosConfig) -> list[Episode]:
    """Round-robin over failure types (then one normal episode) so that stopping early
    still leaves every failure type represented."""
    episodes: list[Episode] = []
    types = list(chaos.failures)
    rounds = max(cfg.collect.chaos_episodes_per_type, cfg.collect.normal_episodes)
    for idx in range(1, rounds + 1):
        if idx <= cfg.collect.chaos_episodes_per_type:
            for failure in types:
                episodes.append(
                    Episode(
                        id=f"{failure}-{idx:02d}",
                        kind="chaos",
                        failure_type=failure,
                        index=idx,
                        users=cfg.collect.load_users,
                        split=cfg.splits.chaos[idx],
                    )
                )
        if idx <= cfg.collect.normal_episodes:
            episodes.append(
                Episode(
                    id=f"normal-{idx:02d}",
                    kind="normal",
                    failure_type=None,
                    index=idx,
                    users=cfg.collect.normal_users[idx - 1],
                    split=cfg.splits.normal[idx],
                )
            )
    return episodes
