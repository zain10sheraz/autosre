# Day 9 — Explain it in an interview: the Fixer, the Reviewer and the PR

**What we built.** After the Investigator diagnoses an incident, the graph continues: `fix` → `review` → `open_pr`. The Fixer works in a throwaway clone of the production checkout. A **rollback** is mechanical (`git revert` of the blamed commit, no LLM). A **code patch** is written by an LLM as exact search/replace edits that we validate and apply. Either way the change is tested in a sandbox container, checked by deterministic guardrails, and (for patches) judged by an LLM reviewer; only then does a publisher push two branches and open a pull request. Config changes, migrations and restarts are only *planned* and wait for a human (Day 10).

**Why this design.**
- **Production is never touched.** The Fixer clones `chaos/workdir/shoplite` (which holds the bad commit in its history) and works there. The PR is made against a `deployed/<incident>` branch holding the code that was running, so the diff on GitHub is exactly the fix.
- **Rollback needs no model.** Reverting a commit is deterministic; asking an LLM to do it adds risk and cost for nothing. The LLM is used only where judgement is needed (writing a patch, reviewing it).
- **LLM edits as search/replace, not unified diffs.** Models are bad at line numbers and hunk headers. `old` must occur exactly once in the file, and all edits are validated before any is written (all-or-nothing). A failure becomes feedback for the next attempt.
- **Guardrails are code, not prompts.** Blocked patterns (only in *added* lines), file scope (only the diagnosed service, `common/`, `tests/`), size limits, tests passing, and an action policy from `configs/agents.yaml`. A model cannot be talked out of them. The publisher also refuses any repo not named `shoplite`, so a typo can never push to `autosre`.
- **The sandbox runs LLM-written code, so it is locked down:** no network, read-only filesystem and mount, all capabilities dropped, 256 MB, hard timeout.

**Verified live** (`make agent TYPE=buggy_commit`, a real injected fault): correct diagnosis (`204dab0`, `price_cents // (10 * (qty - 1))`), rollback branch created in the clone (1 file, 5 lines), 26 sandbox tests passed, all 6 guardrails passed, reviewer `approve`, stopped at a tested local branch because no GitHub token was configured yet.
**The sandbox is a real signal:** at the buggy commit `test_reserve_decrements_stock_and_prices_lines` fails; after the revert all 26 pass (red → green).

**Update, 13 Dec:** the real PR is now verified live (shoplite PR #1, a one-file revert, opened by `make agent TYPE=buggy_commit`). Earlier caveat: the real PR on GitHub. The publisher is tested against a local bare git remote and a fake GitHub client (branches pushed, PR opened with the right head/base, token never in output), but not the real API. `code_patch` was only exercised with scripted LLM replies, not yet live.

**Trade-offs and honest caveats.**
- `rollback` vs `code_patch` is ambiguous for a bad commit: the benchmark label says `code_patch`, the agent chose `rollback` (valid, and the faster mitigation). Day 11 will score by *outcome* (does the fix clear the fault?).
- A run took 35 minutes end to end on this laptop (one triage call alone took 219 s) because the host is memory-starved and free LLM tiers are slow. That is the environment, not the design, but it means these timings are not a benchmark.
- Per-incident branches (`deployed/…`, `autosre/fix-…`) accumulate on the GitHub repo; a cleanup job is future work.

**Q: Why not let the model open the PR directly with tools?** Because the dangerous parts must be code, not prompts. The model proposes edits; code validates them, runs them in an isolated container, enforces policy, and holds the only credentials. Even a fully compromised model output (say, via a log line containing instructions) cannot push to another repo, delete anything, or merge, because those paths do not exist.

**Q: How do you know a "tests passed" result means anything?** We checked it rather than assumed it. At the buggy commit one inventory test fails (it reserves with `qty=1`, which hits the division by zero); after the revert all 26 pass. If the suite had passed on the buggy code, "tests passed" would have been a rubber stamp, and the Reviewer would have had to catch it. I first ran that check on the wrong commit (the *revert* also mentions the feature in its message) and got a misleading "passes"; matching on the exact sha fixed it.
