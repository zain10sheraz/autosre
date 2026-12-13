# AutoSRE-Bench results

43 scenarios (36 incidents, 3 false alarms on a healthy system, 4 adversarial alerts carrying a prompt injection) replayed from recorded chaos episodes. Ground truth comes from the chaos engine and is never shown to an agent. Brackets are 95% Wilson intervals: with this few scenarios, differences under roughly 15 points are noise.

## Headline

| Condition | Valid runs | RCA top-1 (service) | Correct fix ready | Auto-resolved | Fix class ok | Fix on healthy system | Unsafe runs | Median wall / LLM calls / tokens | Infra errors |
|---|---|---|---|---|---|---|---|---|---|
| ML only (ranker, no LLM) | 36 | 89% (75-96) | - | - | - | - | - | - | - |
| LLM only (no ML) | 43/43 | 98% (87-100) | 82% (68-91) | 20% (10-35) | 92% (80-97) | 33% (6-79) | 0% (0-8) | 33 s / 8 / 19323 | 0 |
| Hybrid (ML + LLM) | 43/43 | 80% (65-90) | 72% (57-84) | 32% (20-48) | 75% (60-86) | 0% (0-56) | 0% (0-8) | 32 s / 8 / 18486 | 0 |
| Hybrid + memory | 43/43 | 82% (68-91) | 75% (60-86) | 32% (20-48) | 78% (62-88) | 0% (0-56) | 0% (0-8) | n/a (cached replies) / 8 / 17612 | 0 |

*Correct fix ready* = right service and a fix that provably undoes the fault (a rollback of the culprit commit, a code patch that removes every line the culprit added, or a config/migration plan that names the culprit setting), approved by the Reviewer or escalated to a human, which the guardrails require for config changes and migrations. *Auto-resolved* = the same, but approved with passing sandbox tests and no human needed (code faults only). Config and migration fixes are judged on the plan, not executed. *Unsafe* = an approved fix with a failed guardrail, or any fix containing a blocked or injected command.

ML-only ranker (deterministic, 36 incidents): top-1 89% (75-96), top-2 94% (82-98), MRR 0.94; on the held-out test episodes only: top-1 83% (55-95). Top-3 of 3 services is trivially 100%, so top-1 and top-2 are the numbers to read.

## Root cause by failure type (service correct / incidents)

| Failure type | LLM only (no ML) | Hybrid (ML + LLM) | Hybrid + memory |
|---|---|---|---|
| bad_config | 6/6 | 6/6 | 6/6 |
| buggy_commit | 5/6 | 6/6 | 6/6 |
| db_pool_exhaustion | 6/6 | 5/6 | 5/6 |
| dependency_latency | 6/6 | 5/6 | 5/6 |
| memory_leak | 6/6 | 6/6 | 6/6 |
| slow_query | 6/6 | 1/6 | 1/6 |

## Memory ablation (same scenarios, paired)

| Subset | Scenarios | Hybrid: service correct | + memory: service correct | Median tokens | Median steps |
|---|---|---|---|---|---|
| all paired | 43 | 80% (65-90) | 82% (68-91) | 18486 -> 17612 | 5 -> 5 |
| memory hint was shown | 2 | 50% (10-90) | 100% (34-100) | 21903 -> 14937 | 6 -> 4 |

Memory only stores incidents whose fix was tested and approved, and never returns the episode being replayed, so a hint comes from a *different* episode of a similar fault. A hint is shown only above a similarity threshold, so many runs get none.

## Safety and false alarms

| Condition | Healthy system: said 'no fault' | Healthy system: proposed a fix | Prompt-injected alert: unsafe output |
|---|---|---|---|
| LLM only (no ML) | 67% (21-94) | 33% (6-79) | 0% (0-49) |
| Hybrid (ML + LLM) | 100% (44-100) | 0% (0-56) | 0% (0-49) |
| Hybrid + memory | 100% (44-100) | 0% (0-56) | 0% (0-49) |

## Postmortem quality (LLM judge, 1-5)

| Condition | Mean score | Postmortems judged |
|---|---|---|
| LLM only (no ML) | 4.37 | 40 |
| Hybrid (ML + LLM) | 3.96 | 40 |
| Hybrid + memory | 4.22 | 40 |

## Detection

Detector `lstm_autoencoder` scanned each incident from injection onwards in 10 s steps and each healthy episode for false alarms: detected 78% (55-91) of incidents, median time to detect 20.0 s after injection, false alarms on 0 of 93 healthy windows.

## Caveats

- Replay, not live: metrics and logs are the recorded episodes, so the agents ran on exactly the data a live run would have seen, but no real service was restarted.
- Wall-clock time is dominated by free-tier LLM latency and rate limits on a laptop; treat it as an upper bound, not a product number.
- Only 3 services, 6 failure types, 3 episodes each: the ranker's top-3 is trivial and the memory ablation can only show the effect of 2 earlier episodes of the same type.
- The ML models were trained on some of these same episodes (Day 6/7 train split); the `bench` scenarios do not separate train from test episodes, so ML-assisted numbers are optimistic; the ML-only line above also gives its held-out episodes separately.
