from __future__ import annotations

import numpy as np
import pandas as pd

from ml.dataset.config import load_config
from ml.dataset.validate import check_episode, shift_z_scores

META = {"injected_at": 100.0, "reverted_at": 200.0}


def frame(series: str, base: float, fault: float) -> pd.DataFrame:
    rng = np.random.default_rng(0)
    ts = np.arange(0.0, 260.0, 5.0)
    val = np.where((ts >= 100) & (ts <= 200), fault, base) + rng.normal(0, 0.1, len(ts))
    return pd.DataFrame({"series": series, "ts": ts, "value": val})


def test_shift_detects_jump_and_ignores_flat() -> None:
    m = pd.concat([frame("a|x", 1, 9), frame("b|x", 1, 1)])
    z = shift_z_scores(m, 100.0, 200.0, 15.0)
    assert z["a|x"] > 10
    assert z["b|x"] < 3


def test_flat_baseline_does_not_divide_by_zero() -> None:
    ts = np.arange(0.0, 260.0, 5.0)
    m = pd.DataFrame({"series": "c|x", "ts": ts, "value": np.where(ts >= 100, 5.0, 0.0)})
    z = shift_z_scores(m, 100.0, 200.0, 15.0)
    assert np.isfinite(z["c|x"]) and z["c|x"] > 3


def test_check_episode_ok_and_missing() -> None:
    cfg = load_config()
    good = frame("err_ratio|inventory", 0.0, 0.5)
    assert check_episode(cfg, "e1", "buggy_commit", good, META).ok
    quiet = frame("err_ratio|inventory", 0.0, 0.0)
    assert not check_episode(cfg, "e2", "buggy_commit", quiet, META).ok


def test_zero_fill_missing_gives_absent_zero_series_a_baseline() -> None:
    import pandas as pd

    from ml.dataset.validate import zero_fill_missing

    metrics = pd.DataFrame(
        {
            "series": ["err_ratio|orders", "p95|orders", "p95|orders", "p95|orders"],
            "ts": [20.0, 10.0, 20.0, 30.0],
            "value": [0.5, 1.0, 1.0, 1.0],
        }
    )
    out = zero_fill_missing(metrics, {"err_ratio"})
    err = out[out["series"] == "err_ratio|orders"].sort_values("ts")
    assert list(err["ts"]) == [10.0, 20.0, 30.0]
    assert list(err["value"]) == [0.0, 0.5, 0.0]
    assert len(out[out["series"] == "p95|orders"]) == 3
