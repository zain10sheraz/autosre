# AutoSRE-Bench

Replays 43 recorded incidents through the real agents and scores them against the chaos
engine's ground truth. Design and limits: `docs/decisions/0003-replay-benchmark.md`.

```bash
make bench            # ML baselines + all runs (resumable) + postmortem judge + report
make bench-report     # re-score what is already saved -> bench/results/latest.md
make baseline         # you play the SRE: timed manual investigations (needs make up-all)
```

| File | What |
| --- | --- |
| `scenarios/*.yaml` | 36 incidents, 3 false alarms, 4 prompt-injected alerts (`make bench-scenarios`) |
| `replay.py` | `ReplayProm` / `ReplayLoki`: answer the tools' queries from `data/raw`, never past the alert time |
| `runner.py` | conditions `llm_only`, `hybrid`, `hybrid_memory`; resumable; never pushes to GitHub |
| `ml_baselines.py` | ML-only RCA (the ranker alone) and detector time-to-detect / false alarms |
| `score.py` | pure scoring: RCA, resolution, unsafe actions, false actions, cost |
| `judge.py` | LLM judge for postmortems (1-5) |
| `manual.py` | the timed human baseline |
| `results/` | `latest.md` and `latest.json` (committed); `runs/` raw agent states (git-ignored) |
