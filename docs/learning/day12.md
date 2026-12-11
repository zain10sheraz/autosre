# Day 12 — Explain it in an interview: the eval gate and deployment

## What we built
A CI gate that blocks merges which lower benchmark accuracy, GHCR image builds, a Helm chart for
ShopLite, and a Grafana dashboard for the AutoSRE control plane.

## Why this design
CI has no GPU, no stack, no data (DVC) and must not spend LLM quota. So the gate uses a 320 KB
committed smoke set: the ranker is re-run for real on 10 incidents' metric windows, and 10
recorded agent runs are re-scored with the real scorer against a committed baseline. Any drop
fails the PR.

## One trade-off
Determinism over coverage: the gate cannot re-run the LLM, so a prompt regression is caught only if
the author re-records the runs. I say this in the code and the PR instead of calling it an LLM
regression test. The alternative (committing the LLM cache so prompts replay) breaks on every
prompt edit, and needs quota to refresh.

## Two interview questions
**Q: How do you keep an LLM system from silently regressing?** Pin a labelled benchmark, score it
with deterministic code, store a baseline, fail CI under it; re-record runs when behaviour changes
and review the baseline diff like a code change. Know what the gate can't see.

**Q: Why is there no API image or k3d run?** The API imports torch and mlflow, so an image is
multi-GB and the laptop has 8 GB; I lint and render the chart in CI and say it was never installed.

## The 3 things to understand
1. A gate must run offline and deterministically, or it will be disabled the first time it flakes.
2. Be explicit about what a check does NOT cover.
3. Memory limits in the chart matter: the memory-leak fault relies on the container being OOM-killed.
