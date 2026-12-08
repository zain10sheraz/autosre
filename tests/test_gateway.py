"""Gateway tests with a fake completion function: no network, no keys."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import fakeredis
import pytest

from gateway.cache import ResponseCache
from gateway.client import AllModelsFailedError, LLMGateway
from gateway.config import LLMConfig

CONFIG = LLMConfig.model_validate(
    {"tasks": {"triage": {"models": ["groq/fast-model", "gemini/backup-model"]}}}
)
MESSAGES = [{"role": "user", "content": "Is checkout down?"}]


class RateLimitError(Exception):
    pass


def fake_response(text: str) -> Any:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text))],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
    )


class FakeCompletion:
    def __init__(self, failing_models: set[str]) -> None:
        self.failing = failing_models
        self.calls: list[str] = []

    def __call__(self, model: str, **_: Any) -> Any:
        self.calls.append(model)
        if model in self.failing:
            raise RateLimitError("429 Too Many Requests")
        return fake_response(f"answer from {model}")


def make_gateway(fake: FakeCompletion) -> LLMGateway:
    cache = ResponseCache(fakeredis.FakeRedis(), ttl_seconds=60)
    return LLMGateway(config=CONFIG, cache=cache, completion_fn=fake)


def test_uses_first_model_when_healthy() -> None:
    fake = FakeCompletion(failing_models=set())
    result = make_gateway(fake).complete("triage", MESSAGES)
    assert result.model == "groq/fast-model"
    assert result.prompt_tokens == 10
    assert not result.cached


def test_falls_back_on_rate_limit() -> None:
    fake = FakeCompletion(failing_models={"groq/fast-model"})
    result = make_gateway(fake).complete("triage", MESSAGES)
    assert result.model == "gemini/backup-model"
    assert result.attempts == ["groq/fast-model", "gemini/backup-model"]


def test_second_call_is_served_from_cache() -> None:
    fake = FakeCompletion(failing_models=set())
    gw = make_gateway(fake)
    first = gw.complete("triage", MESSAGES)
    second = gw.complete("triage", MESSAGES)
    assert second.cached
    assert second.content == first.content
    assert fake.calls == ["groq/fast-model"]


def test_raises_when_every_model_fails() -> None:
    fake = FakeCompletion(failing_models={"groq/fast-model", "gemini/backup-model"})
    with pytest.raises(AllModelsFailedError):
        make_gateway(fake).complete("triage", MESSAGES)


def test_empty_reply_falls_back_and_is_not_cached() -> None:
    calls: list[str] = []

    def completion(model: str, **_: Any) -> Any:
        calls.append(model)
        return fake_response("" if model == "groq/fast-model" else "real answer")

    gw = LLMGateway(
        config=CONFIG,
        cache=ResponseCache(fakeredis.FakeRedis(), ttl_seconds=60),
        completion_fn=completion,
    )
    result = gw.complete("triage", MESSAGES)
    assert result.model == "gemini/backup-model"
    assert result.content == "real answer"
    assert gw.complete("triage", MESSAGES).cached  # the good answer is cached, not the empty one
    assert calls == ["groq/fast-model", "gemini/backup-model"]


def test_all_empty_replies_raise() -> None:
    gw = LLMGateway(
        config=CONFIG,
        cache=ResponseCache(fakeredis.FakeRedis(), ttl_seconds=60),
        completion_fn=lambda model, **_: fake_response("  "),
    )
    with pytest.raises(AllModelsFailedError, match="empty reply"):
        gw.complete("triage", MESSAGES)


def test_unknown_task_is_rejected() -> None:
    with pytest.raises(KeyError):
        make_gateway(FakeCompletion(set())).complete("nope", MESSAGES)
