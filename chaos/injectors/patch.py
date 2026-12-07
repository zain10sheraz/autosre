"""Bad-release failures: a real commit lands in the production checkout and the service restarts."""

from __future__ import annotations

from typing import Any

from ..config import REPO_ROOT
from . import register
from .base import Injector, InjectResult


@register("patch")
class PatchInjector(Injector):
    def _restart(self) -> None:
        self.ctx.runtime.recreate(self.spec.target)
        self.ctx.runtime.wait_healthy(self.spec.target)

    def inject(self) -> InjectResult:
        params, wd = self.spec.params, self.ctx.workdir
        sha = wd.apply_patch(REPO_ROOT / params["patch"], params["commit_message"])
        wd.record_deploy(self.spec.target, "code", sha, params["release_note"])
        self._restart()
        return InjectResult(deploy_ref=sha, state={"sha": sha})

    def revert(self, state: dict[str, Any]) -> None:
        wd = self.ctx.workdir
        already = wd.is_reverted(state["sha"])  # an interrupted earlier revert may have landed
        new_sha = wd.revert_commit(state["sha"])
        if not already:
            wd.record_deploy(
                self.spec.target, "code", new_sha, "rollback: " + self.spec.params["release_note"]
            )
        self._restart()  # always restart: the container may still run the old code
