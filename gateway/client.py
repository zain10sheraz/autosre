"""LLM gateway: one call site for every agent.

- Routes each task to an ordered list of models (configs/llm.yaml)
- Falls back to the next model on rate limits (HTTP 429) or provider errors
- Caches responses in Redis
- Records latency, tokens and estimated cost per call
"""

from __future__ import annotations

import logging
import os
import re
import time
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from gateway.cache import ResponseCache, cache_key
from gateway.config import LLMConfig, load_config

log = logging.getLogger("autosre.gateway")


class LLMResult(BaseModel):
    task: str
    model: str
    content: str
    cached: bool
    latency_ms: int
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    attempts: list[str] = []


class AllModelsFailedError(RuntimeError):
    pass


CompletionFn = Callable[..., Any]


def _default_completion() -> CompletionFn:
    import litellm

    litellm.suppress_debug_info = True
    # A task-level param such as reasoning_effort may not exist for every provider in a
    # fallback chain; drop it for that provider instead of failing the call.
    litellm.drop_params = True
    completion: CompletionFn = litellm.completion
    return completion


def _estimate_cost(response: Any) -> float:
    try:
        import litellm

        return float(litellm.completion_cost(completion_response=response) or 0.0)
    except Exception:  # free models or unknown pricing
        return 0.0


def _redis_from_env() -> Any | None:
    url = os.getenv("REDIS_URL")
    if not url:
        return None
    try:
        import redis

        client = redis.Redis.from_url(url)
        client.ping()
        return client
    except Exception as exc:
        log.warning("Redis unavailable, cache disabled: %s", exc)
        return None


RETRY_HINT = re.compile(r"try again in (?:(\d+)m)?\s*(\d+(?:\.\d+)?)s", re.IGNORECASE)


def retry_after_seconds(exc: Exception) -> float | None:
    """Seconds a provider says to wait ("Please try again in 21.495s"), if this is a rate limit."""
    text = str(exc)
    is_rate_limit = "ratelimit" in type(exc).__name__.lower() or "429" in text
    if not is_rate_limit:
        return None
    match = RETRY_HINT.search(text)
    if match is None:
        return None
    return int(match.group(1) or 0) * 60 + float(match.group(2))


class LLMGateway:
    def __init__(
        self,
        config: LLMConfig | None = None,
        cache: ResponseCache | None = None,
        completion_fn: CompletionFn | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config or load_config()
        if cache is None:
            enabled = os.getenv("LLM_CACHE_ENABLED", "true").lower() == "true"
            ttl = int(os.getenv("LLM_CACHE_TTL_SECONDS", "604800"))
            cache = ResponseCache(_redis_from_env(), ttl_seconds=ttl, enabled=enabled)
        self.cache = cache
        self._completion = completion_fn or _default_completion()
        self._sleep = sleep_fn

    def complete(
        self,
        task: str,
        messages: list[dict[str, Any]],
        *,
        use_cache: bool = True,
        **overrides: Any,
    ) -> LLMResult:
        d = self.config.defaults
        models = self.config.models_for(task)  # raises KeyError for an unknown task
        params: dict[str, Any] = {
            "temperature": d.temperature,
            "max_tokens": d.max_tokens,
            **self.config.params_for(task),
            **overrides,
        }
        key = cache_key(task, messages, params)

        if use_cache and (hit := self.cache.get(key)) is not None:
            return LLMResult(**{**hit, "cached": True, "latency_ms": 0})

        attempts: list[str] = []
        last_error: Exception | None = None
        for sweep in range(1 + d.rate_limit_retry_passes):
            rate_limit_waits: list[float] = []
            for model in models:
                for _ in range(d.max_retries_per_model):
                    attempts.append(model)
                    start = time.perf_counter()
                    try:
                        response = self._completion(
                            model=model,
                            messages=messages,
                            timeout=d.timeout_seconds,
                            **params,
                        )
                    except Exception as exc:  # rate limit, auth, timeout, provider outage
                        last_error = exc
                        log.warning("LLM call failed task=%s model=%s error=%s", task, model, exc)
                        if (wait := retry_after_seconds(exc)) is not None:
                            rate_limit_waits.append(wait)
                        continue

                    content = response.choices[0].message.content or ""
                    if not content.strip():
                        # Thinking models can burn the whole budget on reasoning, and gpt-oss on
                        # Groq returns nothing when it tries a native tool call. An empty reply is
                        # a failed attempt: never return it, never cache it, try the next model.
                        last_error = RuntimeError("empty reply")
                        log.warning("LLM empty reply task=%s model=%s", task, model)
                        continue

                    usage = getattr(response, "usage", None)
                    result = LLMResult(
                        task=task,
                        model=model,
                        content=content,
                        cached=False,
                        latency_ms=int((time.perf_counter() - start) * 1000),
                        prompt_tokens=getattr(usage, "prompt_tokens", 0) or 0,
                        completion_tokens=getattr(usage, "completion_tokens", 0) or 0,
                        cost_usd=_estimate_cost(response),
                        attempts=attempts,
                    )
                    log.info(
                        "LLM ok task=%s model=%s latency_ms=%d tokens=%d",
                        task,
                        model,
                        result.latency_ms,
                        result.prompt_tokens + result.completion_tokens,
                    )
                    if use_cache:
                        self.cache.set(key, result.model_dump(exclude={"cached", "latency_ms"}))
                    return result

            # Every model failed this sweep. If the best-placed model only needs a short pause
            # (free tiers limit tokens per minute), wait for it and sweep once more.
            last_sweep = sweep == d.rate_limit_retry_passes
            if (
                last_sweep
                or not rate_limit_waits
                or min(rate_limit_waits) > (d.max_rate_limit_wait_seconds)
            ):
                break
            pause = min(rate_limit_waits) + 0.5
            log.warning("LLM rate limited on task=%s: waiting %.1fs, then retrying", task, pause)
            self._sleep(pause)

        raise AllModelsFailedError(
            f"All models failed for task '{task}' (tried {attempts}). Last error: {last_error}"
        )
