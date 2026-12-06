"""Bad-migration failures: SQL runs against Postgres (no service restart needed)."""

from __future__ import annotations

import hashlib
from typing import Any

from . import register
from .base import Injector, InjectResult


@register("sql")
class SqlInjector(Injector):
    def inject(self) -> InjectResult:
        params, rt = self.spec.params, self.ctx.runtime
        if setup := params.get("setup_sql"):
            rt.psql(setup)  # idempotent data seeding, e.g. make the table big enough to matter
        rt.psql(params["inject_sql"])
        ref = "migration-" + hashlib.sha256(params["inject_sql"].encode()).hexdigest()[:7]
        self.ctx.workdir.record_deploy(self.spec.target, "migration", ref, params["release_note"])
        return InjectResult(deploy_ref=ref, state={})

    def revert(self, state: dict[str, Any]) -> None:
        params = self.spec.params
        self.ctx.runtime.psql(params["revert_sql"])
        ref = "migration-" + hashlib.sha256(params["revert_sql"].encode()).hexdigest()[:7]
        self.ctx.workdir.record_deploy(
            self.spec.target, "migration", ref, "rollback: " + params["release_note"]
        )
