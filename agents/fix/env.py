"""What the fix nodes need from the outside world, grouped so tests can swap each piece."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from agents.fix.publish import Publisher
from agents.fix.sandbox import Sandbox


@dataclass
class FixEnv:
    source: Path  # the production checkout (cloned, never modified)
    workspace_root: Path  # where fix clones live
    sandbox: Sandbox
    publisher: Publisher | None  # None: no token, so the run stops at a tested local branch
