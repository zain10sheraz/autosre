# LinkedIn post (draft; replace the bracketed numbers once the benchmark is finished)

I built an open-source AI SRE in 14 days on an 8 GB laptop with free-tier models.

AutoSRE detects a broken service, finds the root cause, writes a fix, tests it in a sandbox,
asks a human to approve, and opens the pull request with a postmortem.

What I think matters more than the demo is how I measured it. AutoSRE-Bench replays 43 injected
incidents through the real agents with ablations:

- ML root-cause ranker alone: 89% correct service (83% on held-out episodes)
- Hybrid ML + LLM agents: 82% correct service, a correct fix ready in 74% of runs, zero unsafe actions, including against prompt-injected alerts
- The surprise: the plain ML ranker names the service as well as the LLM system. The LLM earns its place by writing the fix, the explanation and the postmortem.
- Failures I published: slow-query incidents (1 of 6), and my first LLM-only number was just API quota running out, so I fixed the scorer and refused to publish it.
- [LLM-only baseline: X%] [manual on-call baseline: median N minutes vs the agent's M]

Built with LangGraph, PyTorch, FastAPI, Next.js, Postgres/pgvector, Prometheus/Loki, Docker, Helm.
A CI gate blocks merges that lower the benchmark.

Repo: https://github.com/zain10sheraz/autosre

#AIOps #SRE #LLM #MLOps #opensource
