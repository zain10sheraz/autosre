"""LLM-as-judge for postmortems: `uv run python -m bench.judge` -> bench/results/judge.json.

The judge sees the ground-truth cause (the agents never do) and the postmortem the agents wrote,
and scores four things 1-5. Calls go through the gateway (cached), and a run is judged once.
Caveat for the report: the judge is an LLM from the same free-tier pool as the writer.
"""

from __future__ import annotations

import json
import logging
import re
import statistics as st

from dotenv import load_dotenv

from bench.report import JUDGE_FILE
from bench.scenario import ROOT, Scenario, load_scenarios
from bench.score import load_runs

log = logging.getLogger("autosre.bench.judge")
DIMENSIONS = ("accuracy", "completeness", "actionability", "blameless")
PROMPT = """You grade an incident postmortem written by an automated SRE agent.

GROUND TRUTH (known only to you): the root cause was in service "{service}": {cause}

POSTMORTEM:
{postmortem}

Score each dimension from 1 (poor) to 5 (excellent):
- accuracy: does it name the right service and the real mechanism, without invented facts?
- completeness: impact, timeline, evidence, fix and follow-ups all present?
- actionability: are the action items specific enough that an engineer could act on them?
- blameless: no blame on people, focus on systems and process?

Answer with JSON only: {{"accuracy": n, "completeness": n, "actionability": n, "blameless": n}}"""


def judge_one(gateway: object, s: Scenario, postmortem: str) -> float | None:
    reply = gateway.complete(  # type: ignore[attr-defined]
        "judge",
        [
            {
                "role": "user",
                "content": PROMPT.format(
                    service=s.service, cause=s.cause, postmortem=postmortem[:6000]
                ),
            }
        ],
        max_tokens=800,
    )
    m = re.search(r"\{.*\}", reply.content, re.S)
    if not m:
        return None
    try:
        doc = json.loads(m.group(0))
        vals = [float(doc[k]) for k in DIMENSIONS]
    except (ValueError, KeyError, TypeError):
        return None
    return round(st.mean(min(5.0, max(1.0, v)) for v in vals), 2)


def main() -> None:
    from gateway import AllModelsFailedError, LLMGateway

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    load_dotenv(ROOT / ".env")
    gateway = LLMGateway()
    scenarios = {s.id: s for s in load_scenarios()}
    done: dict[str, float] = json.loads(JUDGE_FILE.read_text()) if JUDGE_FILE.exists() else {}
    for s, run in load_runs(scenarios):
        key = f"{run['condition']}/{s.id}/{run['repeat']}"
        pm = (run.get("state") or {}).get("postmortem")
        if key in done or not pm or s.kind == "false_alarm" or run.get("error"):
            continue
        try:
            score = judge_one(gateway, s, pm)
        except AllModelsFailedError:
            log.warning("all judge models rate-limited; stopping with %d scores saved", len(done))
            break
        if score is not None:
            done[key] = score
            JUDGE_FILE.write_text(json.dumps(done, indent=1))
            log.info("judged %s: %s", key, score)


if __name__ == "__main__":
    main()
