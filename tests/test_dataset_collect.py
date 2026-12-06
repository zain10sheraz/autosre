from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest

from chaos.truth import GroundTruth
from ml.dataset.collect import (
    BaselineNotCalmError,
    Clock,
    Collector,
    EpisodeSuspendedError,
    is_complete,
    series_name,
)
from ml.dataset.config import DatasetConfig, load_config
from ml.dataset.episodes import Episode
from ml.dataset.sources import LogLine, Series

T0 = 1_800_000_003.0


class FakeTime:
    """Wall and monotonic clocks that advance on sleep; `suspend()` moves only the wall clock."""

    def __init__(self) -> None:
        self.wall, self.mono_t = T0, 0.0

    def clock(self) -> Clock:
        def sleep(s: float) -> None:
            self.wall += s
            self.mono_t += s

        return Clock(now=lambda: self.wall, mono=lambda: self.mono_t, sleep=sleep)

    def suspend(self, seconds: float) -> None:
        self.wall += seconds


class FakeProm:
    def __init__(self, rate: float | None = 8.0, err: float | None = 0.0) -> None:
        self.rate, self.err = rate, err
        self.queries: list[str] = []

    def instant(self, expr: str) -> float | None:
        return self.rate if "requests" in expr else self.err

    def query_range(self, expr: str, start: float, end: float, step: int) -> list[Series]:
        self.queries.append(expr)
        pts = [(start + i * step, float(i)) for i in range(int((end - start) // step) + 1)]
        return [Series({"service": "orders", "job": "orders"}, pts)]


class FakeLoki:
    def paged(self, query: str, start: float, end: float, page_s: int, limit: int) -> list[LogLine]:
        service = query.split('"')[1]
        return [LogLine(int(start * 1e9), service, "INFO", '{"msg": "request"}')]


class FakeChaos:
    def __init__(self, time_: FakeTime) -> None:
        self.time, self.active = time_, False
        self.calls: list[tuple[str, str]] = []
        self.truth: GroundTruth | None = None

    def inject(self, failure_type: str) -> GroundTruth:
        self.calls.append(("inject", failure_type))
        self.time.clock().sleep(20)  # a real inject takes a while to go live
        self.active = True
        self.truth = GroundTruth(
            run_id=f"r-{failure_type}",
            failure_type=failure_type,
            service="payments",
            cause="c",
            description="d",
            fix_class="config_change",
            injector="env",
            injected_at=datetime.fromtimestamp(self.time.wall, UTC),
        )
        return self.truth

    def revert(self) -> GroundTruth:
        self.calls.append(("revert", ""))
        self.active = False
        assert self.truth is not None
        self.truth.reverted_at = datetime.fromtimestamp(self.time.wall, UTC)
        return self.truth

    def has_active(self) -> bool:
        return self.active


class FakeLoad:
    def __init__(self) -> None:
        self.users: list[int] = []

    def ensure_users(self, users: int) -> None:
        self.users.append(users)


def cfg() -> DatasetConfig:
    c = load_config()
    c.collect.pre_seconds, c.collect.hold_seconds, c.collect.post_seconds = 30, 60, 30
    c.collect.normal_seconds, c.collect.cooldown_seconds = 90, 5
    c.collect.hold_overrides = {}
    return c


def make(
    tmp_path: Path, prom: FakeProm | None = None
) -> tuple[Collector, FakeChaos, FakeLoad, FakeTime]:
    ft = FakeTime()
    chaos, load = FakeChaos(ft), FakeLoad()
    col = Collector(
        cfg(),
        tmp_path / "raw",
        chaos,
        load,
        prom or FakeProm(),
        FakeLoki(),  # type: ignore[arg-type]
        ft.clock(),
    )
    return col, chaos, load, ft


CHAOS_EP = Episode(
    id="bad_config-01", kind="chaos", failure_type="bad_config", index=1, users=10, split="train"
)
NORMAL_EP = Episode(
    id="normal-01", kind="normal", failure_type=None, index=1, users=6, split="train"
)


def test_series_name_joins_labels_in_config_order() -> None:
    labels = {"service": "orders", "route": "/orders", "method": "GET"}
    assert series_name("route_p95", labels, ["service", "method", "route"]) == (
        "route_p95|orders|GET|/orders"
    )
    assert series_name("up", {}, ["job"]) == "up|"


def test_chaos_episode_writes_all_artifacts_with_truth_times(tmp_path: Path) -> None:
    col, chaos, load, _ = make(tmp_path)
    out = col.run_episode(CHAOS_EP)

    assert is_complete(out)
    meta = json.loads((out / "meta.json").read_text())
    assert meta["injected_at"] is not None and meta["reverted_at"] > meta["injected_at"]
    assert meta["reverted_at"] - meta["injected_at"] == pytest.approx(60, abs=1)  # the hold
    assert meta["t_end"] - meta["t_start"] >= 30 + 20 + 60 + 30
    assert meta["t_start"] % 5 == 0  # aligned to the query step
    assert chaos.calls == [("inject", "bad_config"), ("revert", "")]
    assert load.users == [10]

    metrics = pd.read_parquet(out / "metrics.parquet")
    assert set(metrics.columns) == {"series", "ts", "value"}
    assert "req_rate|orders" in set(metrics["series"])
    with gzip.open(out / "logs.jsonl.gz", "rt") as fh:
        services = {json.loads(line)["service"] for line in fh}
    assert services == {"orders", "payments", "inventory"}
    assert json.loads((out / "truth.json").read_text())["failure_type"] == "bad_config"


def test_normal_episode_has_no_fault_and_uses_its_load_level(tmp_path: Path) -> None:
    col, chaos, load, _ = make(tmp_path)
    out = col.run_episode(NORMAL_EP)
    meta = json.loads((out / "meta.json").read_text())
    assert meta["injected_at"] is None and meta["reverted_at"] is None
    assert chaos.calls == [] and load.users == [6]
    assert json.loads((out / "truth.json").read_text())["failure_type"] is None


def test_suspended_laptop_discards_the_episode(tmp_path: Path) -> None:
    col, chaos, _, ft = make(tmp_path)
    original = chaos.inject

    def inject_then_suspend(failure_type: str) -> GroundTruth:
        truth = original(failure_type)
        ft.suspend(600)  # wall clock jumps, monotonic does not
        return truth

    chaos.inject = inject_then_suspend  # type: ignore[method-assign]
    with pytest.raises(EpisodeSuspendedError):
        col.run_episode(CHAOS_EP)
    assert not is_complete(tmp_path / "raw" / CHAOS_EP.id)
    assert not chaos.active  # the fault was still reverted


def test_error_mid_episode_still_reverts_the_fault(tmp_path: Path) -> None:
    col, chaos, _, _ = make(tmp_path)
    col.prom.query_range = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("prom down"))  # type: ignore[method-assign,assignment]
    with pytest.raises(RuntimeError, match="prom down"):
        col.run_episode(CHAOS_EP)
    assert not chaos.active
    assert not is_complete(tmp_path / "raw" / CHAOS_EP.id)


def test_uncalm_baseline_is_refused(tmp_path: Path) -> None:
    col, chaos, _, _ = make(tmp_path, FakeProm(rate=8.0, err=0.5))
    with pytest.raises(BaselineNotCalmError):
        col.run_episode(CHAOS_EP)
    assert chaos.calls == []  # never injects onto an already-broken system


def test_no_traffic_is_not_a_calm_baseline(tmp_path: Path) -> None:
    col, _, _, _ = make(tmp_path, FakeProm(rate=None))
    with pytest.raises(BaselineNotCalmError):
        col.run_episode(NORMAL_EP)


def test_collect_all_resumes_skips_complete_and_retries_suspended(tmp_path: Path) -> None:
    col, _, _, ft = make(tmp_path)
    first = col.collect_all([NORMAL_EP, CHAOS_EP])
    assert first.done == ["normal-01", "bad_config-01"] and not first.failed

    second = col.collect_all([NORMAL_EP, CHAOS_EP])  # resume: nothing to redo
    assert second.skipped == ["normal-01", "bad_config-01"] and not second.done

    # one suspended attempt, then success: the episode ends up done, not failed
    real_sleep, calls = col.clock.sleep, {"n": 0}

    def flaky_sleep(s: float) -> None:
        real_sleep(s)
        if s == 90 and calls["n"] == 0:  # normal_seconds
            calls["n"] += 1
            ft.suspend(500)

    col.clock.sleep = flaky_sleep
    third = col.collect_all([NORMAL_EP], force=True)
    assert third.done == ["normal-01"] and "normal-01" not in third.failed
    assert calls["n"] == 1
