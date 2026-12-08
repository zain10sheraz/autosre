# Day 6 — Explain it in an interview: Anomaly detection

**What we built.** Three unsupervised detectors, all trained on healthy windows only, evaluated on held-out incident episodes, tracked in MLflow with the best one registered (`autosre-detector`):
1. **Isolation Forest** on per-window summary statistics (mean/std/min/max/last/slope per metric).
2. **LSTM autoencoder** on the raw 12-step multivariate sequence; score = reconstruction error (mean of the 5 worst series).
3. **Drain3 log-pattern detector**: mines log templates, flags windows that contain templates never seen in healthy traffic.

Results: `docs/results/detection.md` (regenerate with `make detect-train`).

**Why this design.**
- *Unsupervised.* Healthy traffic is plentiful; labelled incidents are rare and each new failure looks different. A model of "normal" can flag failure types it has never seen.
- *Three views, three blind spots.* Metrics models catch latency/saturation shifts; the log detector catches new error messages (a pool timeout, a traceback). The results show they are complementary: logs catch `db_pool_exhaustion` (0.77 recall) where both metric models fail (0.08 / 0.23), and the metric models catch `dependency_latency` (1.00) where logs only get 0.43. That is the argument for the hybrid in Day 7+.
- *Split by episode.* Windows overlap by 50 s, so a random split would leak near-duplicates into the test set.
- *Threshold calibration without touching the test set.* The alert threshold is chosen on out-of-fold scores of the training episodes (GroupKFold by episode).

**Two bugs we found by looking at the numbers (the most important lesson).**
1. *The model learned "which episode is this", not "is it anomalous".* `uptime_s` differed between healthy episodes by 100-500x its within-episode spread (and `rss_mb` by 10-40x). Held-out healthy episodes looked wildly abnormal, which pushed every threshold sky-high. Fix: replace those level series with within-window change (uptime minus elapsed time is 0 unless the process restarted; RSS growth is the leak signal).
2. *F1 is the wrong objective on an imbalanced calibration pool.* The training pool is two-thirds faulty windows, so "alert on everything" scored F1 ~0.8 and the search picked it (100% false-positive rate). We switched to maximising recall minus false-positive rate, which ignores class balance.

**Trade-off.** Simplicity vs accuracy. Unsupervised detectors need no failure labels but are only as good as the healthy baseline: 85 healthy windows from 14 episodes is thin, so thresholds are noisy and test results rest on 7 independent episodes. We report that next to the numbers.

**Honest results (test split, 127 windows, 83 faulty).** LSTM autoencoder: AUROC 0.935, precision 1.00, recall 0.63, F1 0.77, 0% false positives. Isolation Forest: AUROC 0.858, F1 0.75. Log patterns: AUROC 0.807, F1 0.77. `slow_query` is missed by all three (recall 0.00): a missing index only moves one route's latency, which is exactly the silent failure the root-cause ranker and the agents must catch by other means.

**Q: Why an autoencoder rather than a classifier?** A classifier needs labelled examples of each failure and misses new ones. An autoencoder trained only on healthy data reconstructs normal patterns well and unfamiliar ones badly, so it generalises to unseen failure types. The cost is that it cannot say *which* failure it is; that is the job of the ranker and the agents.

**Q: Your recall is only 0.63. Is that good enough?** For a detector that triggers investigation, precision matters as much as recall (alert fatigue), and the three models miss different failures. At this stage the useful number is the per-type recall: it tells us where the hybrid must lean on other signals. We will report detection rate and time-to-detect on the full benchmark in Day 11, not only window-level F1.
