"""Smoke-test every model in configs/llm.yaml: `make llm-ping`."""

from __future__ import annotations

import sys

from dotenv import load_dotenv

from gateway.config import load_config


def main() -> int:
    load_dotenv()
    from gateway.client import _default_completion

    completion = _default_completion()
    config = load_config()
    models = sorted({m for route in config.tasks.values() for m in route.models})
    failures = 0
    print(f"Pinging {len(models)} models...\n")
    for model in models:
        try:
            response = completion(
                model=model,
                messages=[{"role": "user", "content": "Reply with exactly: pong"}],
                max_tokens=512,
                timeout=30,
            )
            reply = (response.choices[0].message.content or "").strip()
            print(f"  OK    {model:<55} -> {reply[:30]!r}")
        except Exception as exc:
            failures += 1
            print(f"  FAIL  {model:<55} -> {type(exc).__name__}: {str(exc)[:80]}")
    print(f"\n{len(models) - failures}/{len(models)} models reachable.")
    if failures:
        print("Tip: a FAIL usually means a missing key in .env")
        print("     or a renamed model ID in configs/llm.yaml.")
    return 0 if failures < len(models) else 1


if __name__ == "__main__":
    sys.exit(main())
