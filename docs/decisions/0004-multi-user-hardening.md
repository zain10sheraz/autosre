# ADR 0004: Make the API survive many visitors, in one process

Status: accepted (13 Dec 2026)

## Context
The console was built for one person on a laptop. Reading the code before a public deploy showed what
would break with a crowd:

- every live-trace stream held a worker thread while it slept, so about 40 viewers would freeze the API;
- every database call opened a new Postgres connection;
- a second user starting an investigation got a 429 instead of waiting;
- nothing limited requests, so sign-in could be brute-forced and one client could hammer the API;
- incident ids were per second, so two users could collide.

## Decision
Stay with **one API process** and add protection in `api/limits.py`:

1. sliding-window **rate limits** per IP (general, writes, sign-in), `429` + `Retry-After`;
2. a **bounded queue** (`queued` status) behind the single running investigation, then a clear `429`;
3. **async, capped live streams** that fall back to polling in the console;
4. a **connection pool** and a 2-second **read cache**;
5. a **read-only guest role** (`AUTOSRE_GUESTS=1`), so a public link never exposes admin actions or LLM spend;
6. uvicorn `--limit-concurrency 500`: shed with `503` instead of running out of memory.

## Why not more workers or a message queue?
The LLM free tier and an 8 GB machine allow one investigation at a time anyway, so a broker (Redis/Celery)
would add moving parts without more throughput. The limits and the queue are per process, which is only
correct with one process; scale vertically. The trade-off is that a restart loses queued work (the row stays
`queued`) and that a single process is a single point of failure. If this ever needed real scale, the queue
moves to Redis and workers become separate containers.

## Measured (`make loadtest`, load generator on the same laptop, so conservative)
See `docs/learning/day15.md` for the table: 0 crashes and 0 failed health checks at every load tested;
about 300 requests/s and p95 under 350 ms at 100 concurrent visitors; overflow shed with 503 beyond ~400.
