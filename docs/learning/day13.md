# Day 13 — Explain it in an interview: the console

## What we built
A Next.js console over the control-plane API: incidents, a live agent trace, approval, postmortems,
the benchmark, and demo buttons to break ShopLite on purpose.

## Why this design
The agent graph already records a trace; the console needs it *while the run happens*. So
`run_incident` streams the state after each LangGraph node, the API saves each snapshot, and a
Server-Sent Events endpoint pushes new trace events to the browser. SSE is one-way and plain
HTTP, which is all a log tail needs (WebSockets would add a protocol for no benefit).
Writes need a bearer token the user pastes into the UI; reads are open; CORS allows only the
console's origin.

## One trade-off
SSE here polls the store once a second instead of pushing from the worker thread: simpler and
survives API restarts of the page, at the cost of up to a second of delay and one DB read per
open stream. Fine for one human; I'd use a pub/sub for many.

## Two interview questions
**Q: How does the approval stay safe from the browser?** Approve only runs one of three audited
actions server-side (publish the tested branch as a PR, restart an allow-listed service, record a
plan); it needs the token, is final, locks against double clicks, and never merges. The browser
sends a name and comment, nothing that chooses the action.

**Q: Why SSE and not polling or WebSockets?** The trace is an append-only log read by one client,
which is the SSE use case; the browser reconnects for free and it goes through plain proxies.

## 3 things to understand
1. Streaming graph state (`stream_mode="values"`) gives progress without changing the nodes.
2. The UI holds no privileges; the API decides what an approval does.
3. Demo controls are off by default and token-protected: a demo feature is still an attack surface.
