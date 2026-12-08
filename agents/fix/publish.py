"""Push the fix branch and open a pull request. The agents never merge.

Safety rules, all enforced here in code:
- only repositories whose name is in `fix.allowed_repo_names` (so never autosre itself);
- never force-push; every incident gets its own two branches;
- the token travels in an environment variable for git, never in argv, a URL or a log line.
"""

from __future__ import annotations

import base64
import os
import subprocess
from pathlib import Path
from typing import Any

from agents.fix.workspace import safe_name
from agents.state import FixResult, PullRequest


class PublishError(RuntimeError):
    pass


class Publisher:
    def __init__(
        self,
        repo: str,
        token: str,
        *,
        allowed_names: list[str],
        base_prefix: str,
        fix_prefix: str,
        remote_url: str | None = None,
        github: Any | None = None,
    ) -> None:
        name = repo.rsplit("/", 1)[-1]
        if "/" not in repo or name not in allowed_names:
            raise PublishError(
                f"refusing to publish to {repo!r}: the repository name must be one of "
                f"{allowed_names}"
            )
        self.repo = repo
        self._token = token
        self.base_prefix = base_prefix
        self.fix_prefix = fix_prefix
        self.remote_url = remote_url or f"https://github.com/{repo}.git"
        self._github = github

    @classmethod
    def from_env(
        cls, *, allowed_names: list[str], base_prefix: str, fix_prefix: str
    ) -> Publisher | None:
        """None when GITHUB_TOKEN / GITHUB_FIX_REPO are not set (the run then stops at a branch)."""
        token = os.getenv("GITHUB_TOKEN", "").strip()
        repo = os.getenv("GITHUB_FIX_REPO", "").strip()
        if not token or not repo or "<" in repo:
            return None
        return cls(
            repo, token, allowed_names=allowed_names, base_prefix=base_prefix, fix_prefix=fix_prefix
        )

    def branch_names(self, incident_id: str) -> tuple[str, str]:
        key = safe_name(incident_id)
        return f"{self.base_prefix}{key}", f"{self.fix_prefix}{key}"

    # ------------------------------------------------------------------------------- git/API
    def _scrub(self, text: str) -> str:
        return text.replace(self._token, "***")

    def _git_env(self) -> dict[str, str]:
        env = dict(os.environ)
        if self.remote_url.startswith("https://"):
            basic = base64.b64encode(f"x-access-token:{self._token}".encode()).decode()
            env.update(
                GIT_CONFIG_COUNT="1",
                GIT_CONFIG_KEY_0="http.extraheader",
                GIT_CONFIG_VALUE_0=f"AUTHORIZATION: basic {basic}",
                GIT_TERMINAL_PROMPT="0",
            )
        return env

    def _push(self, workspace: Path, sha: str, branch: str) -> None:
        proc = subprocess.run(
            ["git", "-C", str(workspace), "push", self.remote_url, f"{sha}:refs/heads/{branch}"],
            capture_output=True,
            text=True,
            env=self._git_env(),
            timeout=120,
        )
        if proc.returncode != 0:
            raise PublishError(
                f"git push {branch} failed: {self._scrub(proc.stderr.strip())[:400]}"
            )

    def _client(self) -> Any:
        if self._github is None:
            from github import Auth, Github

            self._github = Github(auth=Auth.Token(self._token), timeout=30)
        return self._github

    def publish(self, fix: FixResult, incident_id: str, title: str, body: str) -> PullRequest:
        if not (fix.workspace and fix.base_sha and fix.head_sha):
            raise PublishError("nothing to publish: the fix has no commits")
        base_branch, fix_branch = self.branch_names(incident_id)
        workspace = Path(fix.workspace)
        self._push(workspace, fix.base_sha, base_branch)  # the deployed state the PR targets
        self._push(workspace, fix.head_sha, fix_branch)
        try:
            pr = (
                self._client()
                .get_repo(self.repo)
                .create_pull(title=title, body=body, head=fix_branch, base=base_branch)
            )
        except Exception as exc:
            raise PublishError(
                f"opening the pull request failed: {self._scrub(str(exc))[:400]}"
            ) from exc
        return PullRequest(
            opened=True,
            url=pr.html_url,
            number=pr.number,
            branch=fix_branch,
            base_branch=base_branch,
        )
