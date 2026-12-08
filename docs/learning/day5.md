# Day 5 — Explain it in an interview: Labelled incident dataset

**What we built.** A pipeline that turns chaos runs into an ML dataset. `make dataset-collect` runs 21 episodes (6 failure types x 3 runs + 3 normal-load runs) against the live stack and records, for each, the Prometheus metrics (51 series, 5 s step), the Loki logs and the chaos `truth.json`. `dvc repro` then slices those raw episodes into 60 s windows (10 s stride) and writes `windows.parquet` (summary-stat features), `sequences.npy` (raw time series for the LSTM), and `logs.parquet` (labelled log lines for Drain3).

**Why this design.**
- *Labels come from the injector, not from a threshold.* A window is "anomalous" if at least half of it falls inside the injected fault interval; windows straddling the revert are `transition` and excluded from training. That avoids teaching the model that "recovering" equals "healthy".
- *Split by episode, never by window.* Windows overlap (60 s long, 10 s stride), so a random split would leak near-identical windows into the test set. Episodes 1-2 of each type train, episode 3 tests. The summary reports `independent_windows_equivalent` (63) next to the raw count (494 windows, 377 usable) so the numbers are not inflated.
- *Validation against the labels.* `python -m ml.dataset validate` checks that each fault episode really moved its expected metric by at least 3 baseline standard deviations. That is how we found one episode with no visible effect.
- *DVC.* `data/raw` is tracked; the windows stage declares its dependencies (raw data, config, code), so changing the window length reruns only that stage.

**Trade-off.** Realism vs size. Each episode takes ~6 minutes of real time on a 3-core VM, so 21 episodes (~2 h) is the practical size. We chose fewer, verified episodes over many unverified ones, and report the effective sample size honestly. The cost is that test results from Day 6 come from only 7 test episodes, so confidence intervals will be wide.

**Q: Why not split windows randomly?** Adjacent windows share 50 of 60 seconds, so a random split puts near-duplicates in both train and test and inflates F1. Splitting by episode measures generalisation to a new incident, which is what production needs.

**Q: How did you handle metrics that only exist when something goes wrong, like error ratio?** Prometheus returns no series for an error ratio that has always been zero. We mark those metrics `absent: zero` in the config and fill them with explicit zeros, so "no errors" is a real baseline, not missing data. Before that fix validation compared against an empty baseline.
