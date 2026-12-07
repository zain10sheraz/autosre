from __future__ import annotations

import py_compile
from pathlib import Path

import pytest
from chaos_fakes import FakeShell

from chaos.config import REPO_ROOT, load_config
from chaos.injectors import Context, make_injector
from chaos.runtime import Runtime
from chaos.workdir import Workdir

MAIN = Path("inventory/app/main.py")


@pytest.fixture
def real_checkout(tmp_path: Path) -> tuple[Workdir, FakeShell]:
    """A production checkout built from the real victim-app source."""
    workdir = Workdir(tmp_path / "workdir", REPO_ROOT / "victim-app")
    workdir.ensure()
    return workdir, FakeShell()


def injector(name: str, workdir: Workdir, shell: FakeShell):  # type: ignore[no-untyped-def]
    return make_injector(load_config().spec(name), Context(workdir, Runtime(workdir, shell)))


@pytest.mark.parametrize(
    ("failure", "marker"),
    [("memory_leak", "audit_trail.append"), ("buggy_commit", "(10 * (qty - 1))")],
)
def test_patch_applies_to_real_source_compiles_and_reverts_byte_identical(
    real_checkout: tuple[Workdir, FakeShell], failure: str, marker: str
) -> None:
    workdir, shell = real_checkout
    target = workdir.repo / MAIN
    original = target.read_text()
    inj = injector(failure, workdir, shell)

    result = inj.inject()
    assert marker in target.read_text()
    py_compile.compile(str(target), doraise=True)  # a bad release still has to import
    assert result.deploy_ref == workdir.head()
    assert shell.recreated() == ["inventory"]

    inj.revert(result.state)
    assert target.read_text() == original
    assert shell.recreated() == ["inventory", "inventory"]


def test_release_notes_and_rollback_are_in_the_deploy_log(
    real_checkout: tuple[Workdir, FakeShell],
) -> None:
    workdir, shell = real_checkout
    inj = injector("buggy_commit", workdir, shell)
    inj.revert(inj.inject().state)
    summaries = [d["summary"] for d in workdir.deploys()]
    assert summaries[-2:] == [
        "inventory v1.4.1: bulk discount pricing",
        "rollback: inventory v1.4.1: bulk discount pricing",
    ]
    log = workdir.log(5)
    assert "feat(inventory): apply bulk discount to multi-unit lines" in log[1]
    assert log[0].endswith('Revert "feat(inventory): apply bulk discount to multi-unit lines"')


def test_buggy_commit_really_raises_for_single_unit_lines(
    real_checkout: tuple[Workdir, FakeShell],
) -> None:
    """Execute the patched arithmetic: qty=1 must divide by zero, qty=2 must not."""
    workdir, shell = real_checkout
    injector("buggy_commit", workdir, shell).inject()
    source = (workdir.repo / MAIN).read_text()
    expr = next(ln.strip() for ln in source.splitlines() if "bulk_discount =" in ln)
    price_cents = 1899
    assert (
        eval(expr.split("=", 1)[1], {"item": type("I", (), {"price_cents": price_cents}), "qty": 2})
        == 189
    )
    with pytest.raises(ZeroDivisionError):
        eval(expr.split("=", 1)[1], {"item": type("I", (), {"price_cents": price_cents}), "qty": 1})


def test_revert_is_idempotent_after_an_interrupted_rollback(
    real_checkout: tuple[Workdir, FakeShell],
) -> None:
    """The git revert landed but the run was never marked reverted: reverting again must work."""
    workdir, shell = real_checkout
    inj = injector("buggy_commit", workdir, shell)
    result = inj.inject()
    sha = result.state["sha"]
    assert not workdir.is_reverted(sha)

    workdir.revert_commit(sha)  # simulates the rollback that was interrupted afterwards
    assert workdir.is_reverted(sha)
    commits_before = len(workdir.log(20))

    inj.revert(result.state)  # must not raise "nothing to revert"
    assert len(workdir.log(20)) == commits_before  # no second revert commit
    assert shell.recreated()[-1] == "inventory"  # still restarts the service
    assert (
        sum("rollback" in d["summary"] for d in workdir.deploys()) == 0
    )  # no duplicate deploy entry
