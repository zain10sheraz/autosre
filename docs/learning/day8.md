# Day 8 — Explain it in an interview: Agents I (Triage + Investigator)

**What we built.** A LangGraph agent that takes an alert and produces a written, evidence-backed diagnosis. `triage` classifies severity and forms a first hypothesis (using the Day 7 ranker as a hint); `investigate` loops: the LLM requests one read-only probe (`query_metrics`, `search_logs`, `get_recent_deploys`, `git_diff`, `get_service_config`, `rank_root_causes`), reads the result, and either asks for another or finishes; `conclude` forces a best answer if the budget (8 probes) runs out. State is one typed Pydantic `IncidentState`; every LLM call and tool call is recorded as a trace event (and mirrored to Langfuse when keys are set).

**Why this design.**
- **JSON-in-text protocol, not provider tool-calling.** The gateway routes across Groq and Gemini, which have different tool-call formats and a shared cache. One plain-text JSON protocol that every model can follow keeps routing, caching, fallback and testing simple. The cost: we have to validate and retry malformed replies ourselves (`ask_json`).
- **Tools are the only way to see the world, and they are read-only.** Each has a Pydantic argument model; bad arguments come back to the model as text, never as an exception. Outputs are truncated and secrets redacted, and log text is treated as untrusted data (prompt-injection stance).
- **Guards around the model, not trust in the model.** The loop refuses a final answer that (1) comes before any probe, (2) cites a probe result that does not exist, (3) blames a specific change without having read its diff/config, or (4) says "unknown" before 3 probes. Each rule exists because a live run did exactly that.

**Live results** (`make agent TYPE=...`: inject a fault, wait 120 s, investigate, revert, score against the chaos ground truth; `bench/runs/<id>/diagnosis.json`).

| Run | Service | Change ref | Fix class | Notes |
| --- | --- | --- | --- | --- |
| bad_config | ✓ | ✓ | ✓ | one probe; mechanism partly inferred (before the "read the change" rule) |
| buggy_commit | ✓ | ✓ | ✗ (rollback vs label code_patch) | one probe, mechanism guessed |
| memory_leak | ✓ | ✓ | ✗ (code_patch vs label rollback) | invented "global slice"; one probe |
| memory_leak | ✗ | ✗ | ✗ | answered "unknown" after 1 probe, 6 unspent |
| buggy_commit (with guards) | ✓ | ✓ | ✓ | read the diff; quoted `price_cents // (10 * (qty - 1))` |
| memory_leak (with guards) | ✓ | ✓ | ✓ | read the diff; found the unbounded `audit_trail` list |
| bad_config (final code) | ✓ | ✓ | ✓ | right answer but unverified: a 503 burst aborted the loop and `conclude` skipped the guards; since fixed (failed step no longer aborts; forced answers are flagged `UNVERIFIED`) and covered by unit tests, not re-run live |

These are single runs of a nondeterministic system, so they show the loop works, not an accuracy rate. Measuring one needs repeated runs on a scenario set: that is Day 11.

**Trade-offs and honest caveats.**
- `rollback` vs `code_patch` is genuinely ambiguous for a bad commit (reverting it is also a fix). We did not bend the labels or the prompt to match; Day 9–11 will score by *outcome* (does applying the fix clear the fault?).
- Free-tier LLMs dominate latency: runs took 94–365 s, mostly waiting on Groq's 8,000 tokens/min limit and Gemini 503s, not on the agent's own work.
- The agent's diagnosis quality came from guard rules and prompt wording, not from a bigger model; the same prompts may need retuning when models change.

**Q: Why did the agent hallucinate a root cause, and how did you stop it?** Early runs named a commit after a single `get_recent_deploys` call and then invented a mechanism ("a global slice" for a Python service). Timing correlation is persuasive to a model and costs nothing to claim. The fix was structural, not "ask it nicely": the loop rejects a change-blaming answer unless `git_diff` or `get_service_config` has succeeded, and tells the model why. After that the same fault produced a diagnosis quoting the real defect from the diff.

**Q: The first live run returned empty replies. What was wrong?** `gpt-oss` is trained to call tools natively; my prompt described "tools", so it attempted a native function call, and Groq dropped it because none were declared, leaving an empty message. I proved it by looking at the raw response (60 completion tokens, `finish=stop`, no content) and by A/B testing a prompt that says "probes" and "there is no function-calling interface". The gateway now also treats any empty reply as a failed attempt: falls back to the next model and never caches it.
