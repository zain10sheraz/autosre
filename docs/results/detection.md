# Detection results

Trained on 85 healthy windows (episodes 1-2 of each type). Evaluated on the held-out episode 3 of each type: 127 windows, 83 faulty.
Each alert threshold maximises recall minus false-positive rate on out-of-fold scores of the training episodes (the test split never picks it). Windows overlap, so the test set holds only ~7 independent episodes: read differences of a few points as noise.

| model | precision | recall | F1 | AUROC | AUPRC | false-positive rate |
| --- | --- | --- | --- | --- | --- | --- |
| isolation_forest | 0.944 | 0.614 | 0.745 | 0.858 | 0.929 | 0.068 |
| lstm_autoencoder | 1.000 | 0.627 | 0.770 | 0.935 | 0.966 | 0.000 |
| log_patterns | 0.981 | 0.627 | 0.765 | 0.807 | 0.867 | 0.023 |

Recall by failure type (share of that type's test windows that alerted):

| model | bad_config | buggy_commit | db_pool_exhaustion | dependency_latency | memory_leak | slow_query |
| --- | --- | --- | --- | --- | --- | --- |
| isolation_forest | 1.00 | 1.00 | 0.08 | 1.00 | 0.56 | 0.00 |
| lstm_autoencoder | 1.00 | 1.00 | 0.23 | 1.00 | 0.50 | 0.00 |
| log_patterns | 1.00 | 1.00 | 0.77 | 0.43 | 0.56 | 0.00 |
