from __future__ import annotations

from pathlib import Path

from chaos_fakes import make_runtime

from chaos.config import load_config
from chaos.injectors import Context, make_injector


def test_slow_query_seeds_then_drops_the_index_and_revert_recreates_it(tmp_path: Path) -> None:
    workdir, runtime, shell = make_runtime(tmp_path)
    inj = make_injector(load_config().spec("slow_query"), Context(workdir, runtime))

    result = inj.inject()
    assert len(shell.sql) == 2
    assert "generate_series(1, 500000)" in shell.sql[0]
    assert "count(*) FROM orders.orders) < 500000" in shell.sql[0]  # idempotent seed
    assert shell.sql[1] == "DROP INDEX IF EXISTS orders.ix_orders_customer_id;"
    assert result.deploy_ref and result.deploy_ref.startswith("migration-")
    assert shell.recreated() == []  # a migration needs no restart

    inj.revert(result.state)
    assert shell.sql[2].startswith("CREATE INDEX IF NOT EXISTS ix_orders_customer_id")
    summaries = [d["summary"] for d in workdir.deploys()][-2:]
    assert summaries[0] == "orders migration 0007: drop unused index on orders.customer_id"
    assert summaries[1].startswith("rollback: ")


def test_seeded_customers_match_the_load_generator() -> None:
    """The seed must use the customer ids Locust queries, or the scan never matters."""
    sql = load_config().spec("slow_query").params["setup_sql"]
    assert "'cust-' || (g % 200 + 1)" in sql  # locustfile uses cust-1..cust-200
