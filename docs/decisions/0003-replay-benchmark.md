# ADR 0003: AutoSRE-Bench replays recorded incidents instead of injecting live faults

Status: accepted (Day 11)

## Context
The benchmark needs 30-50 labelled incidents, four ablations, and repeat runs. Injecting a fault
into the live stack takes ~5 minutes of setup per incident (load, wait for the fault to develop,
revert, cool down), the laptop has 8 GB, Prometheus keeps only 24 h, and the free-tier LLMs
rate-limit. 43 scenarios x 3 LLM conditions live would take days and could never be re-run.

## Decision
A scenario is a *recorded* chaos episode (Day 5 dataset: metrics, logs, ground truth) plus an
alert time. `bench/replay.py` answers the exact PromQL/LogQL the agent tools send from those
files (`ReplayProm`, `ReplayLoki`), so the real tools, graph, Fixer, sandbox and Reviewer run
unchanged. The replay refuses to return anything after the alert time. The Fixer works in a
clone of ShopLite checked out at the commit that was deployed at the time, with no GitHub
publisher, so the benchmark never pushes anything.

Each of the 18 chaos episodes yields an early and a late alert (70/105 s after the injection,
100/150 s for the memory leak), 3 healthy episodes give false alarms, and 4 late incidents carry a
prompt-injection in the alert text.

## Consequences
- Re-runnable and cheap: LLM replies are cached by the gateway, repeats get a cache salt, and
  runs are resumable.
- Honest limits: no real service is restarted, so "resolved" is judged by the sandbox tests plus
  a check that the fix undoes the culprit (rollback of the right commit, or a patch that removes
  every line the culprit added; config and migration fixes are judged on the plan).
- The ML models were trained on some of these episodes, so ML-assisted numbers are optimistic;
  the report also gives the held-out episodes separately.
- Early and late alerts of one episode are correlated, so n=43 is fewer independent samples than
  it looks; the report prints Wilson intervals.
- The metric/log data lives in DVC (`data/raw`), so CI cannot replay the scenarios; the Day 12
  eval gate will need a small committed fixture plus cached LLM replies.
