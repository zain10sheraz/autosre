# Root-cause ranking results

248 anomalous windows from 18 chaos episodes; candidates are the 3 services ['inventory', 'orders', 'payments']. **Top-3 is trivially 100%**, so we report top-1, top-2 and MRR (mean reciprocal rank). Ties count against the ranker.

*test* = the 6 held-out episodes, parameters tuned on the other 12. *LOEO* = leave-one-episode-out over all 18 episodes (parameters re-tuned each time). Metrics are macro-averaged per episode. With so few episodes, treat differences under ~0.15 as noise.

The *decoy deploys* row adds two random unrelated deploys per window: in this dataset every fault coincides with a deploy, so change correlation alone would look better than it will in production.

| method | test top-1 | test top-2 | test MRR | LOEO top-1 | LOEO top-2 | LOEO MRR |
| --- | --- | --- | --- | --- | --- | --- |
| random (chance) | 0.33 | 0.67 | 0.61 | 0.33 | 0.67 | 0.61 |
| max_anomaly (no graph) | 0.72 | 0.89 | 0.84 | 0.82 | 0.96 | 0.91 |
| graph propagation | 0.67 | 0.71 | 0.78 | 0.70 | 0.71 | 0.80 |
| graph + changes | 0.83 | 0.88 | 0.90 | 0.90 | 0.94 | 0.94 |
| graph + changes (decoy deploys) | 0.72 | 0.86 | 0.84 | 0.75 | 0.90 | 0.86 |

Leave-one-episode-out top-1 by failure type (share of windows):

| method | bad_config | buggy_commit | db_pool_exhaustion | dependency_latency | memory_leak | slow_query |
| --- | --- | --- | --- | --- | --- | --- |
| max_anomaly (no graph) | 1.00 | 0.88 | 1.00 | 1.00 | 0.37 | 0.69 |
| graph propagation | 1.00 | 1.00 | 0.26 | 1.00 | 0.93 | 0.00 |
| graph + changes | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 0.42 |
| graph + changes (decoy deploys) | 0.92 | 1.00 | 0.59 | 0.90 | 0.94 | 0.14 |
