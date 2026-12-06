from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

import pytest

from chaos.config import ChaosConfig, FailureSpec, load_config
from chaos.engine import ChaosEngine, ChaosError
from chaos.injectors import REGISTRY, Injector, InjectResult
from chaos.runtime import Runtime
from chaos.truth import GroundTruth, active_run, all_runs, load_truth
from chaos.workdir import Workdir, WorkdirError


class FakeShell:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.mounted = True

    def run(self, cmd: list[str], *, input_text: str | None = None) -> str:
        self.calls.append(cmd)
        if cmd[:2] == ["docker", "inspect"]:
            return (
                "chaos/workdir"
                if "Mounts" in cmd[3] and self.mounted
                else ("healthy" if "Health" in cmd[3] else "")
            )
        return ""


class FakeInjector(Injector):
    reverted: ClassVar[list[dict[str, Any]]] = []

    def inject(self) -> InjectResult:
        return InjectResult(deploy_ref="abc1234", state={"undo": "x"})

    def revert(self, state: dict[str, Any]) -> None:
        FakeInjector.reverted.append(state)


@pytest.fixture
def source(tmp_path: Path) -> Path:
    src = tmp_path / "victim-app"
    (src / "inventory" / "app").mkdir(parents=True)
    (src / "inventory" / "app" / "main.py").write_text("print('v1')\n")
    return src


@pytest.fixture
def workdir(tmp_path: Path, source: Path) -> Workdir:
    return Workdir(tmp_path / "workdir", source)


@pytest.fixture
def engine(
    tmp_path: Path, workdir: Workdir, monkeypatch: pytest.MonkeyPatch
) -> tuple[ChaosEngine, FakeShell]:
    monkeypatch.setitem(REGISTRY, "env", FakeInjector)
    FakeInjector.reverted = []
    shell = FakeShell()
    spec = FailureSpec(
        target="payments",
        description="d",
        fix_class="config_change",
        injector="env",
        cause="because",
        params={"k": "v"},
    )
    clock = iter(datetime(2026, 12, 6, tzinfo=UTC) + timedelta(seconds=i) for i in range(100))
    eng = ChaosEngine(
        ChaosConfig(failures={"demo": spec}),
        workdir,
        Runtime(workdir, shell),
        runs_dir=tmp_path / "runs",
        now=lambda: next(clock),
        sleep=lambda _s: None,
    )
    return eng, shell


def test_real_config_is_valid_and_has_six_failure_types() -> None:
    cfg = load_config()
    assert set(cfg.failures) == {
        "memory_leak",
        "bad_config",
        "db_pool_exhaustion",
        "slow_query",
        "buggy_commit",
        "dependency_latency",
    }
    assert all(s.cause and s.fix_class for s in cfg.failures.values())


def test_unknown_failure_type_lists_known_ones() -> None:
    with pytest.raises(KeyError, match="memory_leak"):
        load_config().spec("nope")


def test_workdir_creates_git_repo_with_baseline_and_deploy_log(workdir: Workdir) -> None:
    workdir.ensure()
    assert len(workdir.log(10)) == 1
    assert "baseline" in workdir.log()[0]
    assert workdir.deploys()[0]["kind"] == "code"
    workdir.ensure()  # idempotent: no rebuild when the source is unchanged
    assert len(workdir.log(10)) == 1


def test_workdir_patch_and_revert_are_real_commits(workdir: Workdir, tmp_path: Path) -> None:
    workdir.ensure()
    target = workdir.repo / "inventory" / "app" / "main.py"
    patch = tmp_path / "p.patch"
    patch.write_text(
        "--- a/inventory/app/main.py\n+++ b/inventory/app/main.py\n"
        "@@ -1 +1,2 @@\n print('v1')\n+print('leak')\n"
    )
    sha = workdir.apply_patch(patch, "feat: leak")
    assert "leak" in target.read_text()
    assert "print('leak')" in workdir.diff(sha)
    workdir.revert_commit(sha)
    assert target.read_text() == "print('v1')\n"
    assert len(workdir.log(10)) == 3


def test_workdir_rebuilds_when_source_changes_unless_incident_active(
    workdir: Workdir, source: Path
) -> None:
    workdir.ensure()
    (source / "inventory" / "app" / "main.py").write_text("print('v2')\n")
    with pytest.raises(WorkdirError):
        workdir.ensure(allow_reset=False)
    workdir.ensure()
    assert (workdir.repo / "inventory" / "app" / "main.py").read_text() == "print('v2')\n"


def test_env_file_roundtrip(workdir: Workdir) -> None:
    workdir.ensure()
    workdir.write_env({"B": "2", "A": "1"})
    assert workdir.read_env() == {"A": "1", "B": "2"}
    workdir.write_env({})
    assert workdir.read_env() == {}


def test_inject_writes_ground_truth(engine: tuple[ChaosEngine, FakeShell]) -> None:
    eng, _ = engine
    truth = eng.inject("demo")
    saved = load_truth(truth.run_id, eng.runs_dir)
    assert saved.service == "payments"
    assert saved.cause == "because"
    assert saved.deploy_ref == "abc1234"
    assert saved.active
    assert saved.run_id.endswith("-demo")
    assert active_run(eng.runs_dir) == saved


def test_second_inject_is_refused_until_revert(engine: tuple[ChaosEngine, FakeShell]) -> None:
    eng, _ = engine
    eng.inject("demo")
    with pytest.raises(ChaosError, match="still active"):
        eng.inject("demo")


def test_revert_restores_and_stamps_time(engine: tuple[ChaosEngine, FakeShell]) -> None:
    eng, _ = engine
    truth = eng.inject("demo")
    done = eng.revert()
    assert FakeInjector.reverted == [{"undo": "x"}]
    assert done.reverted_at is not None and done.reverted_at > truth.injected_at
    assert active_run(eng.runs_dir) is None
    with pytest.raises(ChaosError, match="no active"):
        eng.revert()
    assert [t.run_id for t in all_runs(eng.runs_dir)] == [truth.run_id]


def test_run_injects_holds_and_reverts_even_on_error(
    engine: tuple[ChaosEngine, FakeShell],
) -> None:
    eng, _ = engine

    def boom(_s: float) -> None:
        raise KeyboardInterrupt

    eng.sleep = boom
    with pytest.raises(KeyboardInterrupt):
        eng.run("demo", duration_s=5)
    assert active_run(eng.runs_dir) is None  # reverted in finally
    assert FakeInjector.reverted


def test_engine_switches_services_to_chaos_mode_when_not_mounted(
    engine: tuple[ChaosEngine, FakeShell],
) -> None:
    eng, shell = engine
    shell.mounted = False
    eng.inject("demo")
    recreate = [c for c in shell.calls if "--force-recreate" in c]
    assert recreate and {"inventory", "payments", "orders"} <= set(recreate[0])


def test_truth_json_is_valid_standalone(engine: tuple[ChaosEngine, FakeShell]) -> None:
    eng, _ = engine
    truth = eng.inject("demo")
    assert GroundTruth.model_validate_json(truth.path(eng.runs_dir).read_text()) == truth
