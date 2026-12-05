"""Load each service's `app` package under a unique name (all three are called `app`)."""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest
from shoplite_common.settings import Settings

ROOT = Path(__file__).resolve().parents[1]


def load_service(name: str) -> ModuleType:
    """Import victim-app/<name>/app as module `<name>_app` and return its `main` module."""
    pkg = f"{name}_app"
    if f"{pkg}.main" not in sys.modules:
        init = ROOT / name / "app" / "__init__.py"
        spec = importlib.util.spec_from_file_location(
            pkg, init, submodule_search_locations=[str(init.parent)]
        )
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        sys.modules[pkg] = module
        spec.loader.exec_module(module)
        importlib.import_module(f"{pkg}.main")
    return sys.modules[f"{pkg}.main"]


@pytest.fixture
def make_settings(tmp_path: Path) -> Callable[[str], Settings]:
    def _make(service: str) -> Settings:
        base = Settings.from_env(service)
        return Settings(
            **{
                **base.__dict__,
                "database_url": f"sqlite:///{tmp_path}/{service}.db",
                "simulated_work_ms": 0.0,
            }
        )

    return _make
