from __future__ import annotations

import gzip
import json
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from ml.dataset.config import DatasetConfig, load_config
from ml.dataset.windows import (
    RawEpisode,
    build_logs,
    build_windows,
    fill_sequences,
    label_timestamp,
    label_window,
    load_episodes,
    run,
    window_stats,
)

T0 = 1_000_000.0
SeriesFn = Callable[[float], float | None]


def write_episode(
    raw: Path,
    ep_id: str,
    *,
    failure: str | None = None,
    split: str = "train",
    duration: int = 300,
    inject: int | None = 100,
    revert: int | None = 160,
    series: dict[str, SeriesFn] | None = None,
    logs: list[tuple[float, str, str]] | None = None,
    complete: bool = True,
) -> None:
    d = raw / ep_id
    d.mkdir(parents=True)
    series = series or {"req_rate|orders": lambda t: 5.0, "p95|orders": lambda t: 0.1}
    rows = []
    for name, fn in series.items():
        for k in range(duration // 5 + 1):
            ts = T0 + 5 * k
            value = fn(ts - T0)
            if value is not None:
                rows.append((name, ts, value))
    pd.DataFrame(rows, columns=["series", "ts", "value"]).to_parquet(d / "metrics.parquet")
    with gzip.open(d / "logs.jsonl.gz", "wt") as fh:
        for ts, service, line in logs or []:
            fh.write(
                json.dumps(
                    {"ts_ns": int(ts * 1e9), "service": service, "level": "INFO", "line": line}
                )
                + "\n"
            )
    (d / "truth.json").write_text(
        json.dumps(
            {
                "failure_type": failure,
                "service": "payments" if failure else None,
                "fix_class": "config_change" if failure else None,
            }
        )
    )
    meta = {
        "status": "complete" if complete else "running",
        "episode": {
            "id": ep_id,
            "kind": "chaos" if failure else "normal",
            "failure_type": failure,
            "index": 1,
            "users": 10,
            "split": split,
        },
        "t_start": T0,
        "t_end": T0 + duration,
        "injected_at": T0 + inject if failure and inject is not None else None,
        "reverted_at": T0 + revert if failure and revert is not None else None,
    }
    (d / "meta.json").write_text(json.dumps(meta))


@pytest.fixture
def cfg() -> DatasetConfig:
    return load_config()


def ep_with(failure: str | None, inject: float | None, revert: float | None) -> RawEpisode:
    return RawEpisode(
        "e",
        "chaos",
        failure,
        "payments",
        "config_change",
        10,
        "train",
        T0,
        None if inject is None else T0 + inject,
        None if revert is None else T0 + revert,
        pd.DataFrame(),
        Path("x"),
    )


def test_label_window_boundaries(cfg: DatasetConfig) -> None:
    """Fault is [100, 160); a window is anomalous when >= 50% of it lies inside."""
    wc, ep = cfg.windows, ep_with("bad_config", 100, 160)
    assert label_window(T0 + 0, T0 + 60, ep, wc) == ("normal", 0.0)  # before the fault
    assert label_window(T0 + 40, T0 + 100, ep, wc) == ("normal", 0.0)  # ends exactly at injection
    assert label_window(T0 + 60, T0 + 120, ep, wc)[0] == "transition"  # 20/60 inside: onset
    assert label_window(T0 + 70, T0 + 130, ep, wc) == ("bad_config", 0.5)  # exactly half counts
    assert label_window(T0 + 80, T0 + 140, ep, wc)[0] == "bad_config"  # 40/60
    assert label_window(T0 + 100, T0 + 160, ep, wc) == ("bad_config", 1.0)  # fully inside
    assert label_window(T0 + 130, T0 + 190, ep, wc)[0] == "bad_config"  # 30/60
    assert label_window(T0 + 140, T0 + 200, ep, wc)[0] == "transition"  # only 20/60 left
    assert label_window(T0 + 160, T0 + 220, ep, wc) == ("transition", 0.0)  # recovering
    assert label_window(T0 + 204, T0 + 264, ep, wc) == ("transition", 0.0)  # <45 s after revert
    assert label_window(T0 + 205, T0 + 265, ep, wc) == ("normal", 0.0)  # recovered


def test_normal_episode_is_always_normal(cfg: DatasetConfig) -> None:
    ep = ep_with(None, None, None)
    assert label_window(T0, T0 + 60, ep, cfg.windows) == ("normal", 0.0)
    assert label_timestamp(T0 + 5, ep, cfg.windows) == "normal"


def test_log_timestamps_are_labelled_by_the_fault_interval(cfg: DatasetConfig) -> None:
    ep, wc = ep_with("bad_config", 100, 160), cfg.windows
    assert label_timestamp(T0 + 99, ep, wc) == "normal"
    assert label_timestamp(T0 + 100, ep, wc) == "bad_config"
    assert label_timestamp(T0 + 160, ep, wc) == "bad_config"
    assert label_timestamp(T0 + 161, ep, wc) == "transition"
    assert label_timestamp(T0 + 205, ep, wc) == "transition"
    assert label_timestamp(T0 + 206, ep, wc) == "normal"


def test_window_count_shape_and_ids(tmp_path: Path, cfg: DatasetConfig) -> None:
    write_episode(tmp_path, "bad_config-01", failure="bad_config", duration=300)
    built = build_windows(cfg, load_episodes(tmp_path))
    frame = built["frame"]
    assert len(frame) == (61 - 12) // 2 + 1  # 61 grid points, 12 per window, stride 2
    assert built["sequences"].shape == (len(frame), 12, 2)
    assert frame["window_id"].iloc[0] == "bad_config-01@0000"
    assert frame["window_id"].is_unique
    assert (frame["t_end"] - frame["t_start"] == 60).all()


def test_chaos_episode_yields_normal_transition_and_anomalous_windows(
    tmp_path: Path, cfg: DatasetConfig
) -> None:
    write_episode(tmp_path, "bad_config-01", failure="bad_config")
    frame = build_windows(cfg, load_episodes(tmp_path))["frame"]
    labels = set(frame["label"])
    assert labels == {"normal", "transition", "bad_config"}
    anomalous = frame[frame["is_anomaly"]]
    assert (anomalous["fault_fraction"] >= 0.5).all()
    assert (anomalous["root_service"] == "payments").all()
    assert frame[frame["label"] == "normal"]["root_service"].isna().all()
    assert not frame[frame["label"] == "transition"]["is_anomaly"].any()


def test_absent_error_series_means_zero_but_absent_latency_stays_unknown(
    tmp_path: Path, cfg: DatasetConfig
) -> None:
    series: dict[str, SeriesFn] = {
        "err_ratio|orders": lambda t: None,
        "p95|orders": lambda t: None,
        "req_rate|orders": lambda t: 4.0,
    }
    write_episode(tmp_path, "normal-01", series=series)
    write_episode(
        tmp_path,
        "normal-02",
        series={
            "p95|orders": lambda t: 0.2,
            "err_ratio|orders": lambda t: 0.0,
            "req_rate|orders": lambda t: 4.0,
        },
    )
    built = build_windows(cfg, load_episodes(tmp_path))
    frame, names = built["frame"], built["series"]
    first = frame[frame["episode_id"] == "normal-01"]
    assert (first["err_ratio|orders__mean"] == 0.0).all()  # no 5xx recorded => zero errors
    assert first["p95|orders__mean"].isna().all()  # no requests => latency unknown
    assert (first["p95|orders__nan_frac"] == 1.0).all()
    j = names.index("p95|orders")
    mask = built["mask"][frame["episode_id"] == "normal-01"]
    assert not mask[:, :, j].any()
    assert (built["sequences"][(frame["episode_id"] == "normal-01").to_numpy()][:, :, j] == 0).all()


def test_series_missing_from_one_episode_are_added_not_dropped(
    tmp_path: Path, cfg: DatasetConfig
) -> None:
    write_episode(tmp_path, "normal-01", series={"req_rate|orders": lambda t: 1.0})
    write_episode(
        tmp_path,
        "normal-02",
        series={"req_rate|orders": lambda t: 1.0, "rss_mb|inventory": lambda t: 100.0},
    )
    built = build_windows(cfg, load_episodes(tmp_path))
    assert built["series"] == ["req_rate|orders", "rss_mb|inventory"]
    first = built["frame"][built["frame"]["episode_id"] == "normal-01"]
    assert first["rss_mb|inventory__mean"].isna().all()


def test_stats_on_a_known_ramp() -> None:
    ramp = (np.arange(12, dtype=float) * 2.0)[None, :, None]  # 0,2,4,...,22 at 5 s steps
    s = window_stats(ramp, step=5)
    assert s["mean"][0, 0] == pytest.approx(11.0)
    assert s["slope"][0, 0] == pytest.approx(0.4)  # 2 units per 5 s
    assert (s["min"][0, 0], s["max"][0, 0], s["last"][0, 0]) == (0.0, 22.0, 22.0)
    assert s["nan_frac"][0, 0] == 0.0


def test_stats_ignore_nan_and_report_all_nan_as_nan() -> None:
    x = np.full((1, 12, 2), np.nan)
    x[0, :6, 0] = 3.0
    s = window_stats(x, step=5)
    assert s["mean"][0, 0] == 3.0 and s["last"][0, 0] == 3.0
    assert s["nan_frac"][0, 0] == 0.5
    assert np.isnan(s["mean"][0, 1]) and s["nan_frac"][0, 1] == 1.0


def test_fill_sequences_forward_fills_inside_a_window_then_zero() -> None:
    x = np.array([[[np.nan], [1.0], [np.nan], [np.nan], [4.0]]])
    assert fill_sequences(x)[0, :, 0].tolist() == [0.0, 1.0, 1.0, 1.0, 4.0]


def test_splits_never_mix_inside_an_episode(tmp_path: Path, cfg: DatasetConfig) -> None:
    write_episode(tmp_path, "a-01", failure="bad_config", split="train")
    write_episode(tmp_path, "a-03", failure="bad_config", split="test")
    frame = build_windows(cfg, load_episodes(tmp_path))["frame"]
    assert frame.groupby("episode_id")["split"].nunique().eq(1).all()
    assert set(frame["split"]) == {"train", "test"}


def test_incomplete_episodes_are_ignored(tmp_path: Path) -> None:
    write_episode(tmp_path, "done-01", failure="bad_config")
    write_episode(tmp_path, "half-02", failure="bad_config", complete=False)
    assert [e.id for e in load_episodes(tmp_path)] == ["done-01"]


def test_logs_are_parsed_and_labelled(tmp_path: Path, cfg: DatasetConfig) -> None:
    lines = [
        (
            T0 + 50,
            "orders",
            json.dumps({"msg": "request", "route": "/orders", "status": 201, "trace_id": "abc"}),
        ),
        (T0 + 120, "payments", "Traceback (most recent call last):"),
        (T0 + 170, "orders", json.dumps({"msg": "request", "status": 502})),
        (T0 + 250, "orders", json.dumps({"msg": "request", "status": 201})),
    ]
    write_episode(tmp_path, "bad_config-01", failure="bad_config", logs=lines)
    logs = build_logs(cfg, load_episodes(tmp_path))
    assert logs["label"].tolist() == ["normal", "bad_config", "transition", "normal"]
    assert logs["is_json"].tolist() == [True, False, True, True]
    assert logs.loc[0, "route"] == "/orders" and logs.loc[0, "trace_id"] == "abc"
    assert logs.loc[1, "msg"].startswith("Traceback")


def test_run_writes_outputs_and_summary_is_consistent(tmp_path: Path, cfg: DatasetConfig) -> None:
    raw, out = tmp_path / "raw", tmp_path / "out"
    write_episode(raw, "bad_config-01", failure="bad_config")
    write_episode(raw, "normal-01", split="test")
    summary = run(raw, out, cfg)
    for name in [
        "windows.parquet",
        "sequences.npy",
        "sequence_mask.npy",
        "sequence_index.json",
        "logs.parquet",
        "summary.json",
    ]:
        assert (out / name).exists(), name
    frame = pd.read_parquet(out / "windows.parquet")
    seq = np.load(out / "sequences.npy")
    assert len(frame) == seq.shape[0] == summary["windows_total"]
    assert (
        summary["windows_usable"] + summary["windows_transition_excluded"]
        == summary["windows_total"]
    )
    assert summary["by_label"]["bad_config"] == int(frame["label"].eq("bad_config").sum())
    assert summary["episodes"] == 2 and summary["series"] == 2
    assert json.loads((out / "sequence_index.json").read_text())["shape"] == list(seq.shape)


def test_build_is_deterministic(tmp_path: Path, cfg: DatasetConfig) -> None:
    raw = tmp_path / "raw"
    write_episode(raw, "bad_config-01", failure="bad_config")
    write_episode(raw, "normal-01")
    run(raw, tmp_path / "a", cfg)
    run(raw, tmp_path / "b", cfg)
    for name in ["windows.parquet", "logs.parquet", "sequences.npy", "summary.json"]:
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes(), name


def test_parse_log_line_coerces_status_to_string() -> None:
    from ml.dataset.windows import parse_log_line

    assert parse_log_line('{"msg": "x", "status": 200}')["status"] == "200"
    assert parse_log_line('{"msg": "x", "status": "confirmed"}')["status"] == "confirmed"
    assert parse_log_line('{"msg": "x"}')["status"] is None
