from __future__ import annotations

from chaos.config import load_config as load_chaos
from ml.dataset.config import load_config


def test_dataset_config_loads_and_is_consistent() -> None:
    cfg = load_config()
    assert cfg.samples_per_window == 12
    assert cfg.windows.length_seconds % cfg.step_seconds == 0
    assert cfg.windows.stride_seconds % cfg.step_seconds == 0
    names = [m.name for m in cfg.metrics]
    assert len(names) == len(set(names)), "metric names must be unique"


def test_every_failure_type_gets_a_hold_time_and_every_episode_a_split() -> None:
    cfg = load_config()
    for failure in load_chaos().failures:
        assert cfg.collect.hold_for(failure) >= 60
    for idx in range(1, cfg.collect.chaos_episodes_per_type + 1):
        assert idx in cfg.splits.chaos
    for idx in range(1, cfg.collect.normal_episodes + 1):
        assert idx in cfg.splits.normal
    assert len(cfg.collect.normal_users) >= cfg.collect.normal_episodes


def test_test_split_is_never_empty() -> None:
    cfg = load_config()
    assert "test" in cfg.splits.chaos.values()
    assert "test" in cfg.splits.normal.values()
