"""Redis-backed response cache so repeated LLM calls (e.g. benchmark reruns) cost nothing."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Protocol


class KVStore(Protocol):
    def get(self, key: str) -> Any: ...
    def set(self, key: str, value: str, ex: int | None = None) -> Any: ...


def cache_key(task: str, messages: list[dict[str, Any]], params: dict[str, Any]) -> str:
    """Deterministic key over the task, messages and generation params (not the model)."""
    payload = json.dumps(
        {"task": task, "messages": messages, "params": params},
        sort_keys=True,
        ensure_ascii=False,
    )
    return "llm:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


class ResponseCache:
    def __init__(self, store: KVStore | None, ttl_seconds: int, enabled: bool = True) -> None:
        self._store = store
        self._ttl = ttl_seconds
        self.enabled = enabled and store is not None

    def get(self, key: str) -> dict[str, Any] | None:
        if not self.enabled or self._store is None:
            return None
        raw = self._store.get(key)
        if raw is None:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        result: dict[str, Any] = json.loads(raw)
        return result

    def set(self, key: str, value: dict[str, Any]) -> None:
        if self.enabled and self._store is not None:
            self._store.set(key, json.dumps(value), ex=self._ttl)
