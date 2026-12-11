# Day 14 - Explain it in an interview: the whole project in 2 minutes

AutoSRE is an AI SRE for a small microservice shop. Chaos injection produces labelled incidents;
Prometheus and Loki collect signals; an ML layer (LSTM autoencoder detector, Drain3 log patterns,
graph root-cause ranker) narrows the search; LangGraph agents (triage, investigator with read-only
tools, fixer that tests in a sandbox, reviewer with guardrails) diagnose, fix and write a
postmortem; a human approves; the PR is opened, never merged.

What I would stress: (1) the benchmark, with ablations and honest failures (the ranker alone matches
the hybrid at root cause; the LLM adds the fix and the explanation), (2) safety design (sandbox,
guardrails, one audited action per approval, prompt-injection scenarios, 0 unsafe outputs), (3)
engineering discipline (eval gate in CI, cached/mocked LLM in tests, memory limits on 8 GB,
scorer bug I found and fixed instead of publishing a flattering number).

## Likely questions
**What would you do with a real budget?** Run the benchmark with a stronger model and repeats,
increase to dozens of services, validate fixes in a staging cluster, and measure MTTR against real
on-call data.

**What is the weakest part?** Small data: 3 services and 3 episodes per fault, so intervals are wide;
the incident memory almost never triggers; the k3d deployment was never run.
