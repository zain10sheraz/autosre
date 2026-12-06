from __future__ import annotations

from pathlib import Path

from chaos_fakes import make_runtime

from chaos.config import FailureSpec, load_config
from chaos.injectors import Context, make_injector


def injector(name: str, tmp_path: Path):  # type: ignore[no-untyped-def]
    workdir, runtime, shell = make_runtime(tmp_path)
    spec: FailureSpec = load_config().spec(name)
    return make_injector(spec, Context(workdir, runtime)), workdir, shell


def test_bad_config_sets_stale_credential_and_does_not_wait_for_health(tmp_path: Path) -> None:
    inj, workdir, shell = injector("bad_config", tmp_path)
    result = inj.inject()
    assert workdir.read_env() == {"PAYMENTS_DB_PASSWORD": "autosre_old"}
    assert shell.recreated() == ["payments"]
    assert not any("Health" in c[3] for c in shell.calls if c[:2] == ["docker", "inspect"])
    assert result.deploy_ref and result.deploy_ref.startswith("config-")


def test_db_pool_exhaustion_shrinks_pool_of_orders(tmp_path: Path) -> None:
    inj, workdir, shell = injector("db_pool_exhaustion", tmp_path)
    inj.inject()
    assert workdir.read_env() == {
        "ORDERS_DB_POOL_SIZE": "1",
        "ORDERS_DB_MAX_OVERFLOW": "0",
        "ORDERS_DB_POOL_TIMEOUT_S": "0.5",
    }
    assert shell.recreated() == ["orders"]


def test_dependency_latency_slows_payments_provider(tmp_path: Path) -> None:
    inj, workdir, _ = injector("dependency_latency", tmp_path)
    inj.inject()
    assert workdir.read_env() == {"PAYMENT_PROVIDER_LATENCY_MS": "3000"}


def test_revert_restores_previous_env_exactly_and_logs_deploys(tmp_path: Path) -> None:
    inj, workdir, shell = injector("dependency_latency", tmp_path)
    workdir.write_env({"UNRELATED": "keep"})
    result = inj.inject()
    assert workdir.read_env() == {"UNRELATED": "keep", "PAYMENT_PROVIDER_LATENCY_MS": "3000"}
    inj.revert(result.state)
    assert workdir.read_env() == {"UNRELATED": "keep"}
    assert shell.recreated() == ["payments", "payments"]
    summaries = [d["summary"] for d in workdir.deploys()]
    assert summaries[-2:] == [
        "payments config: switch payment provider endpoint",
        "revert: payments config: switch payment provider endpoint",
    ]


def test_deploy_log_never_mentions_chaos(tmp_path: Path) -> None:
    inj, workdir, _ = injector("bad_config", tmp_path)
    inj.inject()
    assert "chaos" not in workdir.deploy_log.read_text().lower()
