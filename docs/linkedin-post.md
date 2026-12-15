# LinkedIn post (draft; numbers are final and measured)

I built an open-source AI SRE in 14 days on an 8 GB laptop with free-tier models.

AutoSRE detects a broken service, finds the root cause, writes a fix, tests it in a sandbox,
asks a human to approve, and opens the pull request with a postmortem.

What I think matters more than the demo is how I measured it. AutoSRE-Bench replays 43 injected
incidents through the real agents with ablations:

- ML root-cause ranker alone: 89% correct service (83% on held-out episodes)
- Hybrid ML + LLM agents: 80% correct service, a correct fix ready in 72% of runs, zero unsafe actions, including against prompt-injected alerts
- LLM-only agents (no ML): 98% correct service, 82% correct fix
- The surprise: my hybrid did NOT beat the LLM-only baseline at finding the root cause on 3 services. Where it won was safety: it never proposed a fix on a healthy system (LLM-only did, 1 of 3) and it auto-resolved more incidents (32% vs 20%).
- Failures I published: slow-query incidents (1 of 6 for the hybrid), and my first LLM-only number was just API quota running out, so I fixed the scorer and reran it until it was real.
- Not measured: a human on-call baseline. I built the stopwatch tool (`make baseline`) but did not run it, so I make no claim about beating a person.

Built with LangGraph, PyTorch, FastAPI, Next.js, Postgres/pgvector, Prometheus/Loki, Docker, Helm.
A CI gate blocks merges that lower the benchmark.

Repo: https://github.com/zain10sheraz/autosre

#AIOps #SRE #LLM #MLOps #opensource
