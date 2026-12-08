"""Gateway tests with a fake completion function: no network, no keys."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import fakeredis
import pytest

from gateway.cache import ResponseCache
from gateway.client import AllModelsFailedError, LLMGateway, retry_after_seconds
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


def gateway_with(completion: Any, sleeps: list[float] | None = None) -> LLMGateway:
    return LLMGateway(
        config=CONFIG,
        cache=ResponseCache(fakeredis.FakeRedis(), ttl_seconds=60),
        completion_fn=completion,
        sleep_fn=(sleeps if sleeps is not None else []).append,
    )


def test_waits_out_a_short_rate_limit_then_succeeds() -> None:
    sleeps: list[float] = []
    calls: list[str] = []

    def completion(model: str, **_: Any) -> Any:
        calls.append(model)
        if len(calls) <= 2:  # the whole first sweep is rate limited
            raise RateLimitError(
                "Rate limit reached on tokens per minute. Please try again in 2.5s."
            )
        return fake_response("fine now")

    result = gateway_with(completion, sleeps).complete("triage", MESSAGES)
    assert result.content == "fine now"
    assert sleeps == [3.0]  # the hint plus a half-second margin
    assert calls == ["groq/fast-model", "gemini/backup-model", "groq/fast-model"]


def test_does_not_wait_for_a_long_rate_limit() -> None:
    sleeps: list[float] = []

    def completion(model: str, **_: Any) -> Any:
        raise RateLimitError("Rate limit reached. Please try again in 12m30.5s.")

    with pytest.raises(AllModelsFailedError):
        gateway_with(completion, sleeps).complete("triage", MESSAGES)
    assert sleeps == []


def test_retry_after_parses_seconds_and_minutes_and_ignores_other_errors() -> None:
    assert retry_after_seconds(RateLimitError("try again in 21.495s")) == 21.495
    assert retry_after_seconds(RateLimitError("Try again in 6m10.5s")) == 370.5
    assert retry_after_seconds(RateLimitError("rate limited, no hint")) is None
    assert retry_after_seconds(RuntimeError("503 try again in 5s")) is None


def test_task_params_are_sent_and_call_overrides_win() -> None:
    seen: list[dict[str, Any]] = []

    def completion(model: str, **kwargs: Any) -> Any:
        seen.append(kwargs)
        return fake_response("ok")

    config = LLMConfig.model_validate(
        {
            "tasks": {
                "triage": {"models": ["groq/fast-model"], "params": {"reasoning_effort": "low"}}
            }
        }
    )
    gw = LLMGateway(
        config=config,
        cache=ResponseCache(fakeredis.FakeRedis(), ttl_seconds=60),
        completion_fn=completion,
    )
    gw.complete("triage", MESSAGES)
    gw.complete("triage", MESSAGES, reasoning_effort="high", max_tokens=77)
    assert seen[0]["reasoning_effort"] == "low"
    assert seen[1]["reasoning_effort"] == "high" and seen[1]["max_tokens"] == 77


def test_unknown_task_is_rejected() -> None:
    with pytest.raises(KeyError):
        make_gateway(FakeCompletion(set())).complete("nope", MESSAGES)
