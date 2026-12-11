# Manual baseline

`manual.yaml` holds timed human investigations (written by `make baseline`): how many minutes a
person needs from the alert to a stated root cause using Grafana, Loki and `git log`. The report
shows the median next to the agents' time to a tested fix. Only runs where the person named the
right service are a fair comparison; wrong answers are kept in the file and counted.
