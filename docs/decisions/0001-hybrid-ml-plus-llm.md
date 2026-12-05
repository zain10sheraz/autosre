# ADR 0001: Hybrid ML + LLM agents instead of LLM-only

**Status:** accepted · 2026-12-05

## Context
LLM agents given raw telemetry are slow, expensive and easily misled by noisy logs. Free-tier rate limits make long tool-calling loops risky.

## Decision
Classic ML runs first: anomaly detection on metrics, log template mining, and root-cause ranking on the service dependency graph. Agents start from this short, ranked list and use LLMs for reasoning, explanation and fix generation.

## Consequences
- Fewer LLM calls per incident, so lower cost and fewer rate-limit hits.
- We can measure the value of each part with ablations (LLM-only, ML-only, hybrid, hybrid + memory) in AutoSRE-Bench.
- More components to build in 14 days; the ranker must be ready by Day 7.
