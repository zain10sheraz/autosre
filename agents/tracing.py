"""Tracing: every node, LLM call and tool call is recorded in the incident state, and optionally
forwarded to Langfuse when LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY are set.

The in-state record works offline (tests, benchmark, console), so Langfuse is an add-on: a failure
in the tracing backend is logged and never breaks an investigation.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Literal, Protocol

from agents.state import TraceEvent

log = logging.getLogger("autosre.agents.tracing")

Kind = Literal["node", "llm", "tool"]
PREVIEW_CHARS = 1500


def preview(value: Any) -> str:
    text = value if isinstance(value, str) else repr(value)
    return text if len(text) <= PREVIEW_CHARS else text[:PREVIEW_CHARS] + f"... [{len(text)} chars]"


class Span:
    """Mutable handle a caller fills in while the traced operation runs."""

    def __init__(self) -> None:
        self.output = ""
        self.model: str | None = None
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.cost_usd = 0.0
        self.error = False

    def set(self, **fields: Any) -> None:
        for key, value in fields.items():
            setattr(self, key, value)


class Handle(Protocol):
    def finish(self, name: str, span: Span) -> None: ...


class Tracer(Protocol):
    def observe(self, kind: Kind, name: str, input_text: str) -> Any:
        """Context manager yielding a Handle."""
        ...


class _NoopHandle:
    def finish(self, name: str, span: Span) -> None:
        return None


class NoopTracer:
    @contextmanager
    def observe(self, kind: Kind, name: str, input_text: str) -> Iterator[Handle]:
        yield _NoopHandle()


class _LangfuseHandle:
    def __init__(self, obs: Any, kind: Kind) -> None:
        self.obs = obs
        self.kind = kind

    def finish(self, name: str, span: Span) -> None:
        fields: dict[str, Any] = {"output": span.output}
        if span.error:
            fields.update(level="ERROR", status_message=span.output[:200])
        if self.kind == "llm":
            fields.update(
                model=span.model,
                usage_details={"input": span.prompt_tokens, "output": span.completion_tokens},
                cost_details={"total": span.cost_usd},
            )
        self.obs.update(**fields)


class LangfuseTracer:
    """Forwards spans to Langfuse. Nested `observe` calls nest as parent/child automatically."""

    def __init__(self, client: Any) -> None:
        self.client = client

    @contextmanager
    def observe(self, kind: Kind, name: str, input_text: str) -> Iterator[Handle]:
        as_type = {"node": "span", "llm": "generation", "tool": "tool"}[kind]
        try:
            cm = self.client.start_as_current_observation(
                name=name, as_type=as_type, input=input_text
            )
            obs = cm.__enter__()
        except Exception:
            log.exception("langfuse: could not open observation %s", name)
            yield _NoopHandle()
            return
        try:
            yield _LangfuseHandle(obs, kind)
        except BaseException as exc:
            _safe_exit(cm, type(exc), exc, exc.__traceback__)
            raise
        else:
            _safe_exit(cm, None, None, None)

    def flush(self) -> None:
        try:
            self.client.flush()
        except Exception:
            log.exception("langfuse: flush failed")


def _safe_exit(cm: Any, *exc_info: Any) -> None:
    try:
        cm.__exit__(*exc_info)
    except Exception:
        log.exception("langfuse: could not close observation")


def tracer_from_env() -> Tracer:
    """Langfuse when both keys are configured, otherwise a no-op tracer."""
    if not (os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY")):
        return NoopTracer()
    try:
        from langfuse import get_client

        return LangfuseTracer(get_client())
    except Exception:
        log.exception("langfuse unavailable, tracing to state only")
        return NoopTracer()


class Recorder:
    """Collects TraceEvents for one node execution and mirrors them to the tracer."""

    def __init__(self, tracer: Tracer | None = None) -> None:
        self.tracer: Tracer = tracer or NoopTracer()
        self.events: list[TraceEvent] = []

    @contextmanager
    def span(self, kind: Kind, name: str, input_text: str = "") -> Iterator[Span]:
        span = Span()
        started = time.time()
        with self.tracer.observe(kind, name, preview(input_text)) as handle:
            try:
                yield span
            except Exception as exc:
                span.error = True
                span.output = f"{type(exc).__name__}: {exc}"
                raise
            finally:
                handle.finish(name, span)
                self.events.append(
                    TraceEvent(
                        kind=kind,
                        name=name,
                        started_at=started,
                        duration_ms=int((time.time() - started) * 1000),
                        input=preview(input_text),
                        output=preview(span.output),
                        model=span.model,
                        prompt_tokens=span.prompt_tokens,
                        completion_tokens=span.completion_tokens,
                        cost_usd=span.cost_usd,
                        error=span.error,
                    )
                )
