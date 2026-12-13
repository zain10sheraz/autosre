# Day 15: Hardening and the public pages (13 Dec 2026)

## What we built
- **Multi-user protection** in the API: rate limits, an investigation queue, async capped live streams, a
  Postgres connection pool, read caching, load shedding (ADR 0004).
- **Guest role**: visitors browse read-only, only the admin can start investigations or approve fixes.
- **Console**: an **Overview** page with charts (incidents per day, outcomes, services, live load, benchmark
  comparison), an **About** page (project, pipeline, stack, honest limits, author), guest sign-in, a queue
  indicator and graceful fallbacks when a stream is refused.
- `make loadtest`: a load generator that signs in as many guests and reports latency percentiles.

## Measured
| Visitors (+ live viewers) | Requests/s | p95 read latency | Failures | Notes |
| --- | --- | --- | --- | --- |
| 50 + 30, default limits, one IP | 115 | n/a | 0 | 91% politely refused with 429: the limiter working |
| 50, limits relaxed | 170 | 163 ms | 0 | |
| 100 + 40 | 296 | 342 ms | 0 real* | *6 shed by the old 200-connection cap, since raised |
| 200 + 40 | 181 | 1.4 s | 0 | slower but nothing failed |
| 400 + 40 | 219 | 2.2 s | 54 x 503 (1%) | the 500-connection cap shedding load |

The health endpoint answered every probe at every level. The load generator ran on the same laptop, so the
server had less CPU than in production. The test also **found a real bug**: the container image did not
contain the benchmark report, so the Benchmark page would have been empty after deploy.

## Explain it in an interview
**Why one process and not many workers?** The investigation queue, the stream cap and the rate limiters live
in memory, so they are only correct in one process. The real bottleneck is the LLM free tier (one run at a
time), not CPU; more workers would break the limits without adding throughput.

**How do you stop a crowd taking the server down?** Bounded everything: requests per IP, open streams,
queue length, DB connections, total connections. Each limit fails politely (429 with a retry time, or 503)
instead of letting memory or threads run out. Then you measure it, because untested limits are guesses.

**What was the trade-off?** Simplicity over scale: a restart loses queued work, and one process is a single
point of failure. Fine for a demo or small team; the next step would be a Redis queue and separate workers.

## The 3 things to understand
1. A sync generator in an async framework holds a thread per client: that was the hidden crash at about 40 viewers.
2. Rate limits behind a proxy need the real client IP (`X-Forwarded-For`), but only trust it when the API is not directly reachable.
3. Load-test early: it found a missing file in the image that no unit test would have.
