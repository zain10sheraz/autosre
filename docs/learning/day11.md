# Day 11 — Explain it in an interview: AutoSRE-Bench

## What we built
A benchmark of 43 labelled incidents (36 real faults, 3 false alarms, 4 prompt-injected alerts)
and a harness that runs the whole agent system on them under three ablations: LLM only, ML
ranker + LLM (hybrid), hybrid + incident memory. Plus two no-LLM baselines (the ranker alone and
the detector), a scorer against the chaos engine's ground truth, an LLM judge for postmortems and
a timed manual baseline for a human.

## Why this design
Live fault injection takes minutes per incident and Prometheus keeps 24 h, so the benchmark
**replays recorded episodes**: fake Prometheus/Loki clients answer the exact queries the agent
tools send from the saved files, and refuse anything after the alert time. The real tools,
graph, Fixer, docker sandbox and Reviewer run unchanged, so what is measured is the real system.
Ground truth is never in the alert text (a test checks this).

## One trade-off
Replay is repeatable and cheap, but nothing is really restarted, so "resolved" is judged by
rules: a rollback of the culprit commit, a code patch removing every line the culprit added, or
a config plan naming the culprit setting. Config/migration fixes are escalated to a human by the
guardrails, so the headline separates "correct fix ready" from "auto-resolved".

## Two interview questions
**Q: How do you know your benchmark isn't flattering the system?** Ground truth is hidden from
agents; the replay can't leak the future; I report Wilson intervals (n=43 and the 3 episodes per
fault are correlated, so small gaps are noise); the ML models were trained on some of these
episodes so I also report held-out numbers; and runs killed by LLM quota are excluded and shown,
not counted as agent failures. I also found and fixed my own scorer bug: a provider outage was
being scored as the agent being wrong, which had produced a fake "LLM-only 50%".

**Q: What did the benchmark show?** The ranker alone names the right service 89% of the time (83%
held-out); the hybrid gets 82% but also writes the fix and postmortem, and had no unsafe output,
even with prompt-injected alerts. The hybrid is bad at slow_query (1/6) because the ranker misleads
it. Incident memory rarely triggered, so the ablation shows no effect. LLM-only is incomplete
until the free-tier quotas reset, and I say so in the report.

## The 3 things to understand
1. **Replay vs live**: same code path, recorded inputs, no future leakage.
2. **A benchmark needs a clean notion of infrastructure failure**: otherwise an API outage looks like a model failure.
3. **Report the comparison the data supports**: ML-only beats hybrid at pure RCA here; the LLM's value is the fix, the explanation and the safety behaviour.
