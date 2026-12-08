"""Detection layer: data transforms, threshold calibration, models and log patterns."""

from __future__ import annotations

import numpy as np
import pandas as pd

from ml.detection.config import IsolationForestCfg, LogPatternCfg, LSTMCfg
from ml.detection.data import WindowData, split_windows, stationarize
from ml.detection.metrics import best_youden_threshold, evaluate, oof_threshold, recall_by_label
from ml.detection.models import IsolationForestDetector, LSTMAutoencoderDetector
from ml.logs.patterns import LogPatternDetector, TemplateIndex

STEPS, SERIES = 12, 4


def make_windows(n_healthy: int = 40, n_faulty: int = 20, seed: int = 0) -> WindowData:
    """Healthy = noise around 0; faulty = series 0 shifted by +6 sd. Episodes of 5 windows."""
    rng = np.random.default_rng(seed)
    n = n_healthy + n_faulty
    seq = rng.normal(0, 1, (n, STEPS, SERIES)).astype(np.float32)
    seq[n_healthy:, :, 0] += 6
    y = np.array([False] * n_healthy + [True] * n_faulty)
    meta = pd.DataFrame(
        {
            "window_id": range(n),
            "episode_id": [f"ep{i // 5}" for i in range(n)],
            "split": ["train" if i // 5 < (n // 5) * 0.7 else "test" for i in range(n)],
            "t_start": np.arange(n) * 10.0,
            "t_end": np.arange(n) * 10.0 + 60,
            "label": np.where(y, "bad_config", "normal"),
            "is_anomaly": y,
        }
    )
    feats = np.concatenate([seq.mean(axis=1), seq.std(axis=1)], axis=1).astype(np.float64)
    return WindowData(meta, feats, seq, [f"f{i}" for i in range(feats.shape[1])], list("abcd"))


def test_stationarize_removes_episode_level_and_exposes_restart() -> None:
    series = ["uptime_s|orders", "rss_mb|orders", "cpu|orders"]
    t = np.arange(STEPS) * 5.0
    healthy = np.stack([1000 + t, np.full(STEPS, 120.0), np.full(STEPS, 0.3)], axis=1)
    other_episode = np.stack([90000 + t, np.full(STEPS, 80.0), np.full(STEPS, 0.3)], axis=1)
    restarted = healthy.copy()
    restarted[6:, 0] = np.arange(STEPS - 6) * 5.0  # process restarted mid-window
    leaking = healthy.copy()
    leaking[:, 1] = 120 + np.arange(STEPS) * 4.0
    x = np.stack([healthy, other_episode, restarted, leaking]).astype(np.float32)
    out = stationarize(x, series, step_seconds=5)
    assert np.allclose(out[:2, :, 0], 0, atol=1e-3)  # uptime: 0 while running, any episode
    assert np.allclose(out[:2, :, 1], 0, atol=1e-3)  # rss: flat -> 0 regardless of level
    assert out[2, -1, 0] < -900  # restart is a large negative jump
    assert out[3, -1, 1] > 40  # leak shows as within-window growth
    assert np.allclose(out[:, :, 2], x[:, :, 2])  # other series untouched


def test_split_is_by_episode_and_keeps_both_classes() -> None:
    data = make_windows()
    pool, test = split_windows(data)
    assert set(pool.groups).isdisjoint(set(test.groups))
    assert pool.y.any() and (~pool.y).any()


def test_evaluate_and_threshold_choice() -> None:
    scores = np.array([0.1, 0.2, 0.3, 0.8, 0.9, 0.95])
    y = np.array([False, False, False, True, True, True])
    t = best_youden_threshold(scores, y)
    assert 0.3 <= t < 0.8
    m = evaluate(scores, y, t)
    assert m["precision"] == m["recall"] == m["f1"] == 1.0
    assert m["auroc"] == 1.0


def test_threshold_prefers_few_false_alarms_over_flag_everything() -> None:
    # 90% faulty: "alert on everything" has F1 ~ 0.95 but a 100% false-positive rate.
    rng = np.random.default_rng(1)
    scores = np.concatenate([rng.normal(0, 1, 10), rng.normal(5, 1, 90)])
    y = np.array([False] * 10 + [True] * 90)
    t = best_youden_threshold(scores, y)
    assert evaluate(scores, y, t)["false_positive_rate"] < 0.5


def test_recall_by_label() -> None:
    meta = pd.DataFrame(
        {"label": ["normal", "a", "a", "b"], "is_anomaly": [False, True, True, True]}
    )
    out = recall_by_label(np.array([0.0, 1.0, 0.0, 1.0]), meta, 0.5)
    assert out == {"a": 0.5, "b": 1.0}


def test_isolation_forest_separates_shifted_windows() -> None:
    data = make_windows()
    healthy = data.take(~data.y)
    det = IsolationForestDetector(IsolationForestCfg(n_estimators=50, max_samples="auto"), seed=0)
    det.fit(healthy)
    s = det.score(data)
    assert s[data.y].mean() > s[~data.y].mean()


def test_lstm_autoencoder_scores_faulty_higher_and_is_deterministic() -> None:
    cfg = LSTMCfg(
        hidden=8, latent=3, epochs=15, batch_size=16, lr=0.01, weight_decay=0.0,
        clip_z=10.0, top_k_series=2, torch_threads=1,
    )  # fmt: skip
    data = make_windows()
    healthy = data.take(~data.y)
    a = LSTMAutoencoderDetector(cfg, seed=3)
    a.fit(healthy)
    b = LSTMAutoencoderDetector(cfg, seed=3)
    b.fit(healthy)
    sa = a.score(data)
    assert sa[data.y].mean() > sa[~data.y].mean()
    assert np.allclose(sa, b.score(data), atol=1e-5)


def test_oof_threshold_never_uses_in_sample_scores() -> None:
    data = make_windows(n_healthy=50, n_faulty=25)
    cfg = IsolationForestCfg(n_estimators=30, max_samples="auto")
    t = oof_threshold(lambda: IsolationForestDetector(cfg, 0), data, folds=3)
    det = IsolationForestDetector(cfg, 0)
    det.fit(data.take(~data.y))
    s = det.score(data)
    assert s[~data.y].min() - 0.5 < t < s[data.y].max() + 0.5  # a sane score-scale threshold


def _logs() -> pd.DataFrame:
    def row(ep: str, ts: float, msg: str, split: str, level: str = "INFO") -> dict[str, object]:
        return {
            "episode_id": ep, "split": split, "ts": ts, "service": "orders", "level": level,
            "line": msg, "msg": msg, "route": "/orders", "status": "200", "is_json": True,
        }  # fmt: skip

    rows = [row("e1", 1.0 + i, f"request id {i}", "train") for i in range(20)]
    rows += [row("e2", 100.0 + i, f"request id {i}", "test") for i in range(5)]
    rows += [row("e2", 106.0, "pool timeout waiting for connection", "test", "ERROR")]
    return pd.DataFrame(rows)


def test_template_index_masks_numbers_and_flags_unseen_lines() -> None:
    cfg = LogPatternCfg(sim_th=0.5, depth=4, min_count=1)
    idx = TemplateIndex(cfg)
    idx.fit(["orders INFO request id 1 /orders 200", "orders INFO request id 2 /orders 200"])
    a = idx.assign("orders INFO request id 99 /orders 200")
    assert a != -1 and idx.assign("orders INFO request id 7 /orders 200") == a
    assert idx.assign("orders ERROR pool timeout waiting for connection") == -1


def test_log_pattern_detector_scores_new_templates() -> None:
    cfg = LogPatternCfg(sim_th=0.5, depth=4, min_count=2)
    det = LogPatternDetector(_logs(), cfg)
    meta = pd.DataFrame(
        {
            "episode_id": ["e1", "e2", "e2"],
            "t_start": [0.0, 99.0, 99.0],
            "t_end": [60.0, 105.0, 120.0],
        }
    )
    windows = WindowData(meta, np.zeros((3, 1)), np.zeros((3, 1, 1), np.float32), ["f"], ["s"])
    healthy = WindowData(
        meta.iloc[:1], np.zeros((1, 1)), np.zeros((1, 1, 1), np.float32), ["f"], ["s"]
    )
    det.fit(healthy)
    s = det.score(windows)
    assert s[0] == 0 and s[1] == 0  # familiar lines only
    assert s[2] >= 1  # the pool-timeout line was never seen while healthy
