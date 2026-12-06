from __future__ import annotations

from collections.abc import Callable

from ..config import FailureSpec
from .base import Context, Injector, InjectResult

REGISTRY: dict[str, type[Injector]] = {}


def register(mechanism: str) -> Callable[[type[Injector]], type[Injector]]:
    def wrap(cls: type[Injector]) -> type[Injector]:
        REGISTRY[mechanism] = cls
        return cls

    return wrap


def make_injector(spec: FailureSpec, ctx: Context) -> Injector:
    return REGISTRY[spec.injector](spec, ctx)


__all__ = ["REGISTRY", "Context", "InjectResult", "Injector", "make_injector", "register"]


from . import env, patch  # noqa: E402,F401  (registers the 'env' and 'patch' mechanisms)
