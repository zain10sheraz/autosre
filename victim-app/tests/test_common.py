from __future__ import annotations

from collections.abc import Callable

import pytest
from conftest import load_service
from fastapi.testclient import TestClient
from shoplite_common.settings import Settings


def test_metrics_include_process_memory(make_settings: Callable[[str], Settings]) -> None:
    client = TestClient(load_service("inventory").create_app(make_settings("inventory")))
    body = client.get("/metrics").text
    assert "process_resident_memory_bytes" in body
    assert "process_cpu_seconds_total" in body


def test_empty_env_var_falls_back_to_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DB_POOL_SIZE", "")
    monkeypatch.setenv("DOWNSTREAM_TIMEOUT_S", "")
    settings = Settings.from_env("orders")
    assert settings.db_pool_size == 10
    assert settings.downstream_timeout_s == 2.0


def test_env_var_overrides_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DB_POOL_SIZE", "2")
    assert Settings.from_env("orders").db_pool_size == 2
