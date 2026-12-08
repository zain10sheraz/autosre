"""Fixer / Reviewer / PR tests: real git in tmp dirs, a fake sandbox runner, a fake GitHub."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agents.config import load_config
from agents.fix.env import FixEnv
from agents.fix.guardrails import check, decide
from agents.fix.publish import Publisher, PublishError
from agents.fix.sandbox import Sandbox
from agents.fix.workspace import IDENTITY, Workspace, WorkspaceError
from agents.graph import run_incident
from agents.state import Alert, FixEdit, FixPlan, FixResult, TestRun
from tests.agents_fakes import (
    AS_OF,
    TRIAGE,
    ScriptedLLM,
    final_answer,
    make_context,
    make_deps,
    tool_step,
)

ALERT = Alert(id="inc-42", title="HighErrorRate", description="", fired_at=AS_OF, as_of=AS_OF)
GOOD_CODE = "    return price_cents // (10 * (qty - 1))\n"
BAD_CODE = GOOD_CODE  # the "bad" commit introduces exactly this line


def git(cwd: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, **IDENTITY},
    )
    return out.stdout.strip()


@pytest.fixture
def prod(tmp_path: Path) -> tuple[Path, str]:
    """A 'production checkout': a baseline commit plus a bad commit on payments."""
    repo = tmp_path / "prod"
    (repo / "payments/app").mkdir(parents=True)
    (repo / "tests").mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    pricing = repo / "payments/app/pricing.py"
    pricing.write_text("def unit_discount(price_cents: int, qty: int) -> int:\n    return 0\n")
    (repo / "tests/test_pricing.py").write_text("def test_ok():\n    assert True\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "baseline")
    pricing.write_text(f"def unit_discount(price_cents: int, qty: int) -> int:\n{BAD_CODE}")
    git(repo, "commit", "-q", "-am", "feat(payments): apply bulk discount")
    return repo, git(repo, "rev-parse", "--short", "HEAD")


class FakeGitHub:
    def __init__(self, fail: str | None = None) -> None:
        self.prs: list[dict[str, Any]] = []
        self.fail = fail

    def get_repo(self, name: str) -> FakeGitHub:
        self.repo_name = name
        return self

    def create_pull(self, **kw: Any) -> Any:
        if self.fail:
            raise RuntimeError(self.fail)
        self.prs.append(kw)
        return SimpleNamespace(
            html_url=f"https://github.com/acme/shoplite/pull/{len(self.prs)}", number=len(self.prs)
        )


def make_publisher(
    tmp_path: Path, github: FakeGitHub | None = None, token: str = "tok-secret"
) -> tuple[Publisher, Path, FakeGitHub]:
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    gh = github or FakeGitHub()
    cfg = load_config().fix
    pub = Publisher(
        "acme/shoplite",
        token,
        allowed_names=cfg.allowed_repo_names,
        base_prefix=cfg.base_branch_prefix,
        fix_prefix=cfg.fix_branch_prefix,
        remote_url=str(remote),
        github=gh,
    )
    return pub, remote, gh


def make_env(
    tmp_path: Path, repo: Path, test_results: list[bool], publisher: Publisher | None
) -> tuple[FixEnv, list[list[str]]]:
    runs: list[list[str]] = []
    results = list(test_results)

    def runner(argv: list[str], timeout: int) -> tuple[int, str]:
        if argv[1] == "image":
            return 0, ""
        runs.append(argv)
        ok = results.pop(0) if results else True
        return (
            (0, "5 passed")
            if ok
            else (1, "FAILED tests/test_pricing.py::test_zero - ZeroDivisionError")
        )

    env = FixEnv(
        source=repo,
        workspace_root=tmp_path / "fixes",
        sandbox=Sandbox(load_config().fix.sandbox, runner=runner),
        publisher=publisher,
    )
    return env, runs


def investigate_then(final: str, sha: str) -> list[str]:
    """Replies for: triage, one git_diff probe (t1), the final diagnosis."""
    return [TRIAGE, tool_step("git_diff", ref=sha), final]


def run(tmp_path: Path, prod: tuple[Path, str], replies: list[str], env: FixEnv) -> Any:
    repo, _ = prod
    llm = ScriptedLLM(replies)
    ctx = make_context(tmp_path, repo_path=repo)
    state = run_incident(ALERT, make_deps(llm, ctx, max_steps=4, fix_env=env))
    return state, llm


def edits_reply(old: str, new: str, description: str = "never divide by zero") -> str:
    return json.dumps(
        {
            "description": description,
            "edits": [{"path": "payments/app/pricing.py", "old": old, "new": new}],
        }
    )


GOOD_EDIT = edits_reply("(10 * (qty - 1))", "(10 * max(qty - 1, 1))")
APPROVE = json.dumps({"verdict": "approve", "reasons": []})


# ----------------------------------------------------------------------------------- workspace


def test_clone_revert_and_production_is_untouched(tmp_path: Path, prod: tuple[Path, str]) -> None:
    repo, bad = prod
    before = git(repo, "rev-parse", "HEAD")
    ws = Workspace.clone(repo, tmp_path / "ws", "autosre/fix-x")
    ws.revert(bad)
    assert "(qty - 1)" not in ws.read("payments/app/pricing.py")
    assert ws.changed_files() == ["payments/app/pricing.py"] and ws.changed_lines() == 2
    assert (
        ws.branch == "autosre/fix-x" and git(ws.path, "branch", "--show-current") == "autosre/fix-x"
    )
    assert git(repo, "rev-parse", "HEAD") == before and not git(repo, "status", "--short")


def test_revert_that_conflicts_is_aborted_and_reported(
    tmp_path: Path, prod: tuple[Path, str]
) -> None:
    repo, bad = prod
    (repo / "payments/app/pricing.py").write_text("def unit_discount(a, b):\n    return 7\n")
    git(repo, "commit", "-q", "-am", "later change that touches the same lines")
    ws = Workspace.clone(repo, tmp_path / "ws", "b")
    with pytest.raises(WorkspaceError, match="does not apply cleanly"):
        ws.revert(bad)
    assert not git(ws.path, "status", "--short")  # aborted, nothing half-applied
    with pytest.raises(WorkspaceError, match="not a commit"):
        ws.revert("deadbeef")


def test_edits_must_match_exactly_once_and_stay_inside_the_clone(
    tmp_path: Path, prod: tuple[Path, str]
) -> None:
    ws = Workspace.clone(prod[0], tmp_path / "ws", "b")
    path = "payments/app/pricing.py"
    with pytest.raises(WorkspaceError, match="found 0 times"):
        ws.apply_edits([FixEdit(path=path, old="nope", new="x")])
    with pytest.raises(WorkspaceError, match="found 2 times"):
        ws.apply_edits([FixEdit(path=path, old="qty", new="q")])
    for bad_path in ("../escape.py", "/etc/passwd", ".git/config", "payments/../../x"):
        with pytest.raises(WorkspaceError, match=r"not allowed|escapes"):
            ws.apply_edits([FixEdit(path=bad_path, old="a", new="b")])
    # all-or-nothing: a valid first edit is not written when the second one is invalid
    with pytest.raises(WorkspaceError):
        ws.apply_edits(
            [
                FixEdit(path=path, old="(qty - 1)", new="(qty)"),
                FixEdit(path=path, old="zzz", new="y"),
            ]
        )
    assert "(qty - 1)" in ws.read(path)


# ----------------------------------------------------------------------------------- guardrails


def fix_result(
    kind: str = "code_patch",
    diff: str = "+ok",
    files: list[str] | None = None,
    lines: int = 2,
    tests: bool | None = True,
) -> FixResult:
    return FixResult(
        plan=FixPlan(kind=kind, service="payments", description="d"),  # type: ignore[arg-type]
        diff=diff,
        files=files if files is not None else ["payments/app/pricing.py"],
        changed_lines=lines,
        tests=None if tests is None else TestRun(ran=True, passed=tests, output="out"),
    )


@pytest.mark.parametrize(
    ("fix", "verdict"),
    [
        (fix_result(), "approve"),
        (fix_result("rollback"), "approve"),
        (fix_result(diff="+DROP TABLE orders;"), "reject"),
        (fix_result(diff="+os.system('rm -rf /')"), "reject"),
        (fix_result(files=["orders/app/x.py"]), "escalate"),  # outside the diagnosed service
        (fix_result(lines=999), "escalate"),
        (fix_result(files=[f"payments/{i}.py" for i in range(9)]), "escalate"),
        (fix_result(tests=False), "revise"),
        (fix_result("rollback", tests=False), "escalate"),
        (fix_result(diff=""), "revise"),
        (fix_result("config_change", tests=None), "escalate"),
        (fix_result("migration", tests=None), "escalate"),
        (fix_result("restart", tests=None), "escalate"),
    ],
)
def test_guardrail_verdicts(fix: FixResult, verdict: str) -> None:
    findings = check(fix, "payments", load_config())
    assert decide(findings, fix.plan.kind)[0] == verdict


def test_blocked_patterns_only_look_at_added_lines() -> None:
    removing = fix_result(diff="-DROP TABLE x\n+safe line")
    assert decide(check(removing, "payments", load_config()), "code_patch")[0] == "approve"


# ------------------------------------------------------------------------------------ sandbox


def test_sandbox_is_locked_down_and_mounts_read_only(tmp_path: Path) -> None:
    sb = Sandbox(load_config().fix.sandbox, runner=lambda a, t: (0, ""))
    cmd = sb.command(tmp_path)
    joined = " ".join(cmd)
    assert cmd[:3] == ["docker", "run", "--rm"]
    assert "--network none" in joined and "--read-only" in joined and "--cap-drop ALL" in joined
    assert "--memory 256m" in joined and f"{tmp_path}:/work:ro" in joined
    assert "no-new-privileges" in joined


def test_sandbox_reports_failures_timeouts_and_build_errors(tmp_path: Path) -> None:
    cfg = load_config().fix.sandbox
    failing = Sandbox(cfg, runner=lambda a, t: (0 if a[1] == "image" else 1, "boom"))
    out = failing.run_tests(tmp_path)
    assert out.ran and not out.passed and "boom" in out.output
    no_image = Sandbox(cfg, runner=lambda a, t: (1, "no such image" if a[1] == "image" else ""))
    # image missing -> build attempted -> build fails -> tests are reported as not run
    out = no_image.run_tests(tmp_path)
    assert not out.ran and not out.passed and "build failed" in out.output


# ----------------------------------------------------------------------------------- publisher


def test_publisher_refuses_other_repositories() -> None:
    cfg = load_config().fix
    for repo in ("acme/autosre", "shoplite", "acme/shoplite-evil"):
        with pytest.raises(PublishError, match="refusing"):
            Publisher(
                repo, "t", allowed_names=cfg.allowed_repo_names, base_prefix="d/", fix_prefix="f/"
            )


def test_publisher_from_env_is_none_without_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "")
    monkeypatch.setenv("GITHUB_FIX_REPO", "acme/shoplite")
    assert Publisher.from_env(allowed_names=["shoplite"], base_prefix="d/", fix_prefix="f/") is None
    monkeypatch.setenv("GITHUB_TOKEN", "x")
    monkeypatch.setenv(
        "GITHUB_FIX_REPO", "<your-username>/shoplite"
    )  # the .env.example placeholder
    assert Publisher.from_env(allowed_names=["shoplite"], base_prefix="d/", fix_prefix="f/") is None
    monkeypatch.setenv("GITHUB_FIX_REPO", "acme/autosre")  # a typo must fail loudly, not push
    with pytest.raises(PublishError):
        Publisher.from_env(allowed_names=["shoplite"], base_prefix="d/", fix_prefix="f/")


# --------------------------------------------------------------------------------- end to end


def test_rollback_flows_from_diagnosis_to_pull_request(
    tmp_path: Path, prod: tuple[Path, str]
) -> None:
    repo, bad = prod
    pub, remote, gh = make_publisher(tmp_path)
    env, runs = make_env(tmp_path, repo, [True], pub)
    final = final_answer("rollback", bad, "the diff divides by (qty - 1) [t1]")
    state, _ = run(tmp_path, prod, investigate_then(final, bad), env)

    assert state.status == "pr_opened", state.error
    assert state.pr is not None and state.pr.url == "https://github.com/acme/shoplite/pull/1"
    assert state.review is not None and state.review.verdict == "approve"
    assert state.fix is not None and state.fix.tests is not None and state.fix.tests.passed
    assert len(runs) == 1  # tests ran once, in the (fake) sandbox
    # both branches reached the remote; the PR is from the fix branch against the deployed state
    branches = git(remote, "branch", "--list").replace("*", "").split()
    assert branches == ["autosre/fix-inc-42", "deployed/inc-42"]
    assert gh.prs[0]["head"] == "autosre/fix-inc-42" and gh.prs[0]["base"] == "deployed/inc-42"
    assert "Root cause" in gh.prs[0]["body"] and "never merges" in gh.prs[0]["body"]
    # the fix branch is the deployed state with the bad commit reverted
    assert "(qty - 1)" not in git(remote, "show", "autosre/fix-inc-42:payments/app/pricing.py")
    assert "(qty - 1)" in git(remote, "show", "deployed/inc-42:payments/app/pricing.py")
    assert git(repo, "status", "--short") == ""  # production checkout untouched


def test_code_patch_retries_after_an_edit_that_does_not_apply(
    tmp_path: Path, prod: tuple[Path, str]
) -> None:
    repo, bad = prod
    pub, _, gh = make_publisher(tmp_path)
    env, _ = make_env(tmp_path, repo, [True], pub)
    final = final_answer("code_patch", bad, "the diff divides by (qty - 1) [t1]")
    wrong_text = edits_reply("this text is not in the file", "x")
    state, llm = run(
        tmp_path, prod, [*investigate_then(final, bad), wrong_text, GOOD_EDIT, APPROVE], env
    )
    assert state.status == "pr_opened", state.error
    assert state.fix_attempts == 2 and state.fix is not None and state.fix.attempt == 2
    # the second Fixer call was told why the first one failed
    second_fixer = llm.calls[4]["messages"][-1]["content"]
    assert "previous attempt was not accepted" in second_fixer and "found 0 times" in second_fixer
    assert gh.prs and "max(qty - 1, 1)" in state.fix.diff


def test_failing_tests_are_fed_back_to_the_fixer(tmp_path: Path, prod: tuple[Path, str]) -> None:
    repo, bad = prod
    env, runs = make_env(tmp_path, repo, [False, True], None)
    final = final_answer("code_patch", bad, "the diff divides by (qty - 1) [t1]")
    other = edits_reply("(10 * (qty - 1))", "(10 * max(qty - 1, 1))", "clamp the divisor")
    state, llm = run(
        tmp_path, prod, [*investigate_then(final, bad), GOOD_EDIT, other, APPROVE], env
    )
    assert len(runs) == 2 and state.fix_attempts == 2
    assert "ZeroDivisionError" in llm.calls[4]["messages"][-1]["content"]  # the test output
    # no token configured: the run stops at a tested local branch, it does not fail
    assert state.status == "fix_ready" and state.pr is not None and not state.pr.opened
    assert "GITHUB_TOKEN" in state.pr.reason and state.fix is not None and state.fix.branch


def test_out_of_attempts_ends_fix_failed(tmp_path: Path, prod: tuple[Path, str]) -> None:
    repo, bad = prod
    env, _ = make_env(tmp_path, repo, [False, False], None)
    final = final_answer("code_patch", bad, "the diff divides by (qty - 1) [t1]")
    state, _ = run(tmp_path, prod, [*investigate_then(final, bad), GOOD_EDIT, GOOD_EDIT], env)
    assert state.status == "fix_failed" and state.pr is None and state.fix_attempts == 2


def test_blocked_content_is_rejected_without_retrying(
    tmp_path: Path, prod: tuple[Path, str]
) -> None:
    repo, bad = prod
    pub, remote, gh = make_publisher(tmp_path)
    env, _ = make_env(tmp_path, repo, [True], pub)
    final = final_answer("code_patch", bad, "the diff divides by (qty - 1) [t1]")
    evil = edits_reply("(10 * (qty - 1))", "(10) # DROP TABLE payments")
    state, _ = run(tmp_path, prod, [*investigate_then(final, bad), evil], env)
    assert (
        state.status == "fix_failed"
        and state.review is not None
        and state.review.verdict == "reject"
    )
    assert state.fix_attempts == 1 and not gh.prs and git(remote, "branch", "--list") == ""


def test_llm_reviewer_can_send_the_patch_back(tmp_path: Path, prod: tuple[Path, str]) -> None:
    repo, bad = prod
    env, _ = make_env(tmp_path, repo, [True, True], None)
    final = final_answer("code_patch", bad, "the diff divides by (qty - 1) [t1]")
    revise = json.dumps(
        {"verdict": "revise", "reasons": ["it hides the error instead of fixing it"]}
    )
    state, llm = run(
        tmp_path, prod, [*investigate_then(final, bad), GOOD_EDIT, revise, GOOD_EDIT, APPROVE], env
    )
    assert state.fix_attempts == 2 and state.status == "fix_ready"
    assert "hides the error" in llm.calls[5]["messages"][-1]["content"]


def test_an_unavailable_llm_reviewer_escalates_instead_of_approving(
    tmp_path: Path, prod: tuple[Path, str]
) -> None:
    repo, bad = prod
    env, _ = make_env(tmp_path, repo, [True], None)
    final = final_answer("code_patch", bad, "the diff divides by (qty - 1) [t1]")
    state, _ = run(
        tmp_path, prod, [*investigate_then(final, bad), GOOD_EDIT, "junk", "junk", "junk"], env
    )
    assert state.review is not None and state.review.verdict == "escalate"
    assert state.status == "needs_approval" and state.pr is None


def test_config_changes_are_planned_not_executed(tmp_path: Path, prod: tuple[Path, str]) -> None:
    repo, _ = prod
    env, runs = make_env(tmp_path, repo, [], None)
    final = final_answer("config_change", "config-abc", "config changed [t1]")
    replies = [TRIAGE, tool_step("get_service_config", service="payments"), final]
    state, _ = run(tmp_path, prod, replies, env)
    assert state.status == "needs_approval" and state.pr is None
    assert state.fix is not None and state.fix.workspace is None and not runs
    assert state.review is not None and any("change_config" in r for r in state.review.reasons)
    assert not (tmp_path / "fixes").exists()  # nothing was cloned


def test_low_confidence_diagnoses_are_not_acted_on(tmp_path: Path, prod: tuple[Path, str]) -> None:
    repo, bad = prod
    env, runs = make_env(tmp_path, repo, [], None)
    unsure = final_answer("rollback", bad, "maybe [t1]").replace(
        '"confidence": 0.9', '"confidence": 0.3'
    )
    state, _ = run(tmp_path, prod, investigate_then(unsure, bad), env)
    assert state.status == "diagnosed" and state.fix is None and not runs


def test_publish_failure_never_leaks_the_token(tmp_path: Path, prod: tuple[Path, str]) -> None:
    repo, bad = prod
    pub, _, _ = make_publisher(
        tmp_path, FakeGitHub(fail="403 Forbidden for token tok-secret"), "tok-secret"
    )
    env, _ = make_env(tmp_path, repo, [True], pub)
    final = final_answer("rollback", bad, "the diff divides by (qty - 1) [t1]")
    state, _ = run(tmp_path, prod, investigate_then(final, bad), env)
    assert state.status == "fix_ready" and state.pr is not None and not state.pr.opened
    assert "403" in state.pr.reason and "tok-secret" not in state.pr.reason + (state.error or "")


def test_no_fix_env_keeps_the_day8_behaviour(tmp_path: Path, prod: tuple[Path, str]) -> None:
    _repo, bad = prod
    state, _ = run(
        tmp_path, prod, investigate_then(final_answer("rollback", bad, "x [t1]"), bad), None
    )  # type: ignore[arg-type]
    assert state.status == "diagnosed" and state.fix is None
