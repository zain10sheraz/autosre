# 90-second demo script

Record with the screen recorder you like (Windows: Win+Alt+R). Run `make demo` first, wait for
"Ready" in the console log, close everything else (8 GB RAM). Token pasted into the console.

| Time | Screen | Say |
|---|---|---|
| 0:00-0:10 | Console home | "This is AutoSRE, an open-source AI SRE. Production just broke and nobody is awake." |
| 0:10-0:20 | Click **Inject fault** (buggy_commit) | "I'm shipping a bad commit to a small shop: orders, payments, inventory." |
| 0:20-0:30 | Grafana golden-signals panel going red (or cut to it) | "Errors climb. The detector fires within seconds." |
| 0:30-0:50 | **Investigate**, live trace scrolling | "Triage, then the investigator reads metrics, logs and the deploy history. An ML ranker narrows the search to one service and one change." |
| 0:50-1:05 | Diagnosis + proposed fix + diff + sandbox tests passed | "It finds the commit, writes a rollback, and runs the tests in a sandbox container first." |
| 1:05-1:15 | **Approve** | "Risky actions wait for a human. Approving opens a PR; it never merges." |
| 1:15-1:25 | Postmortem + Benchmark page | "A postmortem is written, and the benchmark shows where it fails too: 43 incidents, ablations, honest numbers." |
| 1:25-1:30 | GitHub repo | "Open source, link below." |

Tips: if the LLM quota is exhausted the run will stop early; do the take after the quotas reset (Gemini ~13:00 PKT). Record the manual baseline (`make baseline`) before the video so the MTTR line is true.
