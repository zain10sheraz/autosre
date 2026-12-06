"""Config-deploy failures: change deploy-time env values and restart the service."""

from __future__ import annotations

from typing import Any

from . import register
from .base import Injector, InjectResult


@register("env")
class EnvInjector(Injector):
    def _apply(self, values: dict[str, str]) -> None:
        wd, rt = self.ctx.workdir, self.ctx.runtime
        wd.write_env(values)
        services = self.spec.params["recreate"]
        rt.recreate(*services)
        # A bad config may leave the service crash-looping; then there is nothing to wait for.
        if self.spec.params.get("wait", "healthy") == "healthy":
            for service in services:
                rt.wait_healthy(service)

    def inject(self) -> InjectResult:
        wd = self.ctx.workdir
        previous = wd.read_env()
        changes = {k: str(v) for k, v in self.spec.params["env"].items()}
        self._apply({**previous, **changes})
        ref = f"config-{wd.config_version()}"
        wd.record_deploy(self.spec.target, "config", ref, self.spec.params["release_note"])
        return InjectResult(deploy_ref=ref, state={"previous_env": previous})

    def revert(self, state: dict[str, Any]) -> None:
        wd, rt = self.ctx.workdir, self.ctx.runtime
        wd.write_env(state["previous_env"])
        services = self.spec.params["recreate"]
        rt.recreate(*services)
        for service in services:
            rt.wait_healthy(service)
        ref = f"config-{wd.config_version()}"
        wd.record_deploy(
            self.spec.target, "config", ref, "revert: " + self.spec.params["release_note"]
        )
