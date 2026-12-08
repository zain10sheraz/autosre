"""Tool framework: Pydantic-validated, read-only, size-limited, secret-safe.

The LLM never calls Python directly. It emits {"tool": name, "args": {...}}; the registry
validates the args against the tool's Pydantic model, runs it, truncates the result, and turns
every failure into text the model can read and recover from (it never raises into the graph).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

SECRET_PATTERN = re.compile(
    r"(?i)((?:password|passwd|secret|token|api[_-]?key)[\"']?\s*[:=]\s*[\"']?)([^\s\"',;]+)"
)


def redact(text: str) -> str:
    """Mask the value of anything that looks like `password=...` / `"token": "..."`."""
    return SECRET_PATTERN.sub(lambda m: f"{m.group(1)}<redacted>", text)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args: type[BaseModel]
    run: Callable[[Any], str]


class ToolRegistry:
    def __init__(self, tools: list[ToolSpec], max_chars: int) -> None:
        self.tools = {t.name: t for t in tools}
        self.max_chars = max_chars

    def names(self) -> list[str]:
        return list(self.tools)

    def describe(self) -> str:
        """Prompt text listing each tool, its arguments and what they mean."""
        blocks = []
        for tool in self.tools.values():
            props = tool.args.model_json_schema().get("properties", {})
            required = set(tool.args.model_json_schema().get("required", []))
            lines = [f"- {tool.name}: {tool.description}"]
            for arg, spec in props.items():
                kind = spec.get("type") or "|".join(
                    str(o.get("type")) for o in spec.get("anyOf", []) if o.get("type") != "null"
                )
                if "enum" in spec:
                    kind = "one of " + ", ".join(map(str, spec["enum"]))
                default = "" if arg in required else f", default {spec.get('default')!r}"
                lines.append(f"    {arg} ({kind}{default}): {spec.get('description', '')}".rstrip())
            blocks.append("\n".join(lines))
        return "\n".join(blocks)

    def call(self, name: str, args: dict[str, Any] | None) -> tuple[str, bool]:
        """Returns (observation text, is_error). Never raises."""
        tool = self.tools.get(name)
        if tool is None:
            return f"Unknown tool {name!r}. Available: {', '.join(self.tools)}.", True
        try:
            parsed = tool.args.model_validate(args or {})
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()
            )
            return f"Invalid arguments for {name}: {problems}", True
        try:
            out = tool.run(parsed)
        except Exception as exc:
            return f"{name} failed: {type(exc).__name__}: {exc}", True
        out = redact(out)
        if len(out) > self.max_chars:
            out = out[: self.max_chars] + f"\n... [truncated, {len(out)} chars total]"
        return out, False
