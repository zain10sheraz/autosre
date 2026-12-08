"""Structured LLM calls through the gateway: ask for one JSON object, validate it, retry on junk.

Why JSON-in-text instead of provider tool-calling: the gateway routes across providers with
different tool-call formats (and caches by message content), so one plain-text protocol that every
model can follow keeps routing, caching and fallback simple and testable.
"""

from __future__ import annotations

import json
from typing import Any, Protocol

from pydantic import BaseModel, ValidationError

from agents.state import Usage
from agents.tracing import Recorder
from gateway import AllModelsFailedError, LLMResult


class Completer(Protocol):
    def complete(
        self, task: str, messages: list[dict[str, Any]], *, use_cache: bool = ..., **overrides: Any
    ) -> LLMResult: ...


class InvalidModelOutputError(RuntimeError):
    pass


def extract_json(text: str) -> Any:
    """First JSON object in `text`, tolerating prose and ```json fences around it."""
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON object found")
    obj, _ = json.JSONDecoder().raw_decode(text[start:])
    return obj


def ask_json[T: BaseModel](
    gateway: Completer,
    task: str,
    messages: list[dict[str, Any]],
    schema: type[T],
    *,
    retries: int,
    max_tokens: int,
    usage: Usage,
    recorder: Recorder,
) -> tuple[T, str]:
    """Returns (validated object, raw reply). Updates `usage`; records one span per attempt."""
    convo = list(messages)
    last_error = ""
    for attempt in range(retries + 1):
        with recorder.span("llm", f"{task}#{attempt + 1}", convo[-1]["content"]) as span:
            try:
                result = gateway.complete(task, convo, max_tokens=max_tokens)
            except AllModelsFailedError as exc:
                # An LLM outage is not a crash: the node degrades to "inconclusive".
                raise InvalidModelOutputError(f"{task}: no model available: {exc}"[:600]) from exc
            span.set(
                output=result.content,
                model=result.model,
                prompt_tokens=result.prompt_tokens,
                completion_tokens=result.completion_tokens,
                cost_usd=result.cost_usd,
            )
        usage.llm_calls += 1
        usage.cached_calls += int(result.cached)
        usage.prompt_tokens += result.prompt_tokens
        usage.completion_tokens += result.completion_tokens
        usage.cost_usd += result.cost_usd
        usage.llm_latency_ms += result.latency_ms
        try:
            return schema.model_validate(extract_json(result.content)), result.content
        except (ValueError, ValidationError) as exc:
            last_error = str(exc)[:400]
            reply = result.content or "(empty reply)"
            convo = [
                *convo,
                {"role": "assistant", "content": reply[:1500]},
                {
                    "role": "user",
                    "content": "That reply was not valid. Problem: "
                    f"{last_error}\nReply with ONLY one JSON object that matches the format.",
                },
            ]
    raise InvalidModelOutputError(f"{task}: no valid JSON after {retries + 1} tries: {last_error}")
