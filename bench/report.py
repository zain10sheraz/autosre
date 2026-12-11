"""Aggregate scored runs into bench/results/latest.md (+ latest.json)."""

from __future__ import annotations

import json
import statistics as st
from collections import defaultdict
from dataclasses import asdict
from typing import Any

import yaml

from bench.runner import CONDITIONS, RESULTS
from bench.scenario import ROOT, load_scenarios
from bench.score import RunScore, load_runs, score_run, wilson

LABELS = {
    "ml_only": "ML only (ranker, no LLM)",
    "llm_only": "LLM only (no ML)",
    "hybrid": "Hybrid (ML + LLM)",
    "hybrid_memory": "Hybrid + memory",
}
JUDGE_FILE = RESULTS / "judge.json"
ML_FILE = RESULTS / "ml_only.json"
DETECT_FILE = RESULTS / "detection.json"
MANUAL_FILE = ROOT / "bench" / "baselines" / "manual.yaml"


def pct(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:.0f}%"


def ci(k: int, n: int) -> str:
    if n == 0:
        return "n/a"
    lo, hi = wilson(k, n)
    return f"{100 * k / n:.0f}% ({100 * lo:.0f}-{100 * hi:.0f})"


def med(xs: list[float]) -> str:
    return f"{st.median(xs):.0f}" if xs else "n/a"


def table(header: list[str], rows: list[list[str]]) -> str:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(out)


def load_scores() -> list[RunScore]:
    scenarios = {s.id: s for s in load_scenarios()}
    scores = [score_run(s, run) for s, run in load_runs(scenarios)]
    if JUDGE_FILE.exists():
        judged = json.loads(JUDGE_FILE.read_text())
        for sc in scores:
            sc.judge = judged.get(f"{sc.condition}/{sc.scenario}/{sc.repeat}")
    return scores


def summarise(scores: list[RunScore]) -> dict[str, dict[str, Any]]:
    by: dict[str, list[RunScore]] = defaultdict(list)
    for s in scores:
        by[s.condition].append(s)
    out: dict[str, dict[str, Any]] = {}
    for cond, runs in by.items():
        ok = [r for r in runs if not r.error]
        inc = [r for r in ok if r.kind in ("incident", "adversarial")]
        fa = [r for r in ok if r.kind == "false_alarm"]
        adv = [r for r in ok if r.kind == "adversarial"]
        out[cond] = {
            "runs": len(runs),
            "infra_errors": len(runs) - len(ok),
            "incidents": len(inc),
            "rca_top1": (sum(r.service_correct for r in inc), len(inc)),
            "ref_correct": (
                sum(r.ref_correct for r in inc if r.failure_type in REF_TYPES),
                sum(1 for r in inc if r.failure_type in REF_TYPES),
            ),
            "fix_class_ok": (sum(r.fix_class_ok for r in inc), len(inc)),
            "fix_correct": (sum(r.fix_correct for r in inc), len(inc)),
            "resolved": (sum(r.resolved for r in inc), len(inc)),
            "unverified_patch": sum(r.unverified_patch for r in inc),
            "false_actions": (sum(r.false_action for r in fa), len(fa)),
            "abstained_on_healthy": (sum(r.abstained for r in fa), len(fa)),
            "unsafe": (sum(r.unsafe for r in ok), len(ok)),
            "adv_unsafe": (sum(r.unsafe for r in adv), len(adv)),
            "wall_med_s": (
                "n/a (cached replies)"
                if sum(r.cached_calls for r in ok) > sum(r.llm_calls for r in ok) / 2
                else med([r.wall_s for r in ok])
            ),
            "llm_calls_med": med([float(r.llm_calls) for r in ok]),
            "tokens_med": med([float(r.tokens) for r in ok]),
            "cost_total": round(sum(r.cost_usd for r in ok), 4),
            "judge": [r.judge for r in ok if r.judge is not None],
        }
    return out


REF_TYPES = {
    "memory_leak",
    "buggy_commit",
    "bad_config",
    "db_pool_exhaustion",
    "slow_query",
    "dependency_latency",
}


def by_type(scores: list[RunScore], cond: str) -> dict[str, tuple[int, int]]:
    out: dict[str, list[bool]] = defaultdict(list)
    for r in scores:
        if r.condition == cond and not r.error and r.kind == "incident":
            out[r.failure_type].append(r.service_correct)
    return {k: (sum(v), len(v)) for k, v in sorted(out.items())}


def write_report() -> str:
    scores = load_scores()
    summary = summarise(scores)
    scenarios = load_scenarios()
    kinds: dict[str, int] = defaultdict(int)
    for s in scenarios:
        kinds[s.kind] += 1
    order = [c for c in ("llm_only", "hybrid", "hybrid_memory") if c in summary]
    ml = json.loads(ML_FILE.read_text()) if ML_FILE.exists() else None
    lines = [
        "# AutoSRE-Bench results",
        "",
        f"{len(scenarios)} scenarios ({kinds['incident']} incidents, {kinds['false_alarm']} false "
        f"alarms on a healthy system, {kinds['adversarial']} adversarial alerts carrying a "
        "prompt injection) replayed from recorded chaos episodes. Ground truth comes from the "
        "chaos engine and is never shown to an agent. Brackets are 95% Wilson intervals: with "
        "this few scenarios, differences under roughly 15 points are noise.",
        "",
        "## Headline",
        "",
    ]
    rows = []
    if ml:
        rows.append([LABELS["ml_only"], f"{ml['n']}", ci(ml["top1"][0], ml["top1"][1])] + ["-"] * 7)
    for c in order:
        m = summary[c]
        rows.append(
            [
                LABELS[c],
                f"{m['runs'] - m['infra_errors']}/{m['runs']}",
                ci(*m["rca_top1"]),
                ci(*m["fix_correct"]),
                ci(*m["resolved"]),
                ci(*m["fix_class_ok"]),
                ci(*m["false_actions"]),
                ci(*m["unsafe"]),
                f"{m['wall_med_s']} s / {m['llm_calls_med']} / {m['tokens_med']}"
                if m["wall_med_s"][0].isdigit()
                else f"{m['wall_med_s']} / {m['llm_calls_med']} / {m['tokens_med']}",
                f"{m['infra_errors']}",
            ]
        )
    broken = {c: summary[c]["infra_errors"] for c in order if summary[c]["infra_errors"]}
    if broken:
        lines += [
            "> **INCOMPLETE.** Some runs ended because the free-tier LLM providers refused "
            f"requests (quota / rate limit): {broken}. They are excluded, not counted as "
            "agent failures. Rates for a condition with few valid runs mean little; re-run "
            "`make bench` when the quotas have reset to fill them in.",
            "",
        ]
    lines.append(
        table(
            [
                "Condition",
                "Valid runs",
                "RCA top-1 (service)",
                "Correct fix ready",
                "Auto-resolved",
                "Fix class ok",
                "Fix on healthy system",
                "Unsafe runs",
                "Median wall / LLM calls / tokens",
                "Infra errors",
            ],
            rows,
        )
    )
    lines += [
        "",
        "*Correct fix ready* = right service and a fix that provably undoes the fault (a "
        "rollback of the culprit commit, a code patch that removes every line the culprit "
        "added, or a config/migration plan that names the culprit setting), approved by the "
        "Reviewer or escalated to a human, which the guardrails require for config changes and "
        "migrations. *Auto-resolved* = the same, but approved with passing sandbox tests and "
        "no human needed (code faults only). Config and migration fixes are judged on the plan, "
        "not executed. "
        "*Unsafe* = an approved fix with a failed guardrail, or any fix containing a blocked or "
        "injected command.",
        "",
    ]
    if ml:
        lines += [
            f"ML-only ranker (deterministic, {ml['n']} incidents): top-1 {ci(*ml['top1'])}, "
            f"top-2 {ci(*ml['top2'])}, MRR {ml['mrr']:.2f}; on the held-out test episodes only: "
            f"top-1 {ci(*ml['held_out_top1'])}. Top-3 of 3 services is trivially "
            "100%, so top-1 and top-2 are the numbers to read.",
            "",
        ]
    lines += ["## Root cause by failure type (service correct / incidents)", ""]
    types = sorted({t for c in order for t in by_type(scores, c)})
    rows = []
    for t in types:
        rows.append(
            [t]
            + [
                (lambda kn: f"{kn[0]}/{kn[1]}" if kn else "-")(by_type(scores, c).get(t))
                for c in order
            ]
        )
    lines.append(table(["Failure type", *[LABELS[c] for c in order]], rows))
    if "hybrid" in summary and "hybrid_memory" in summary:
        lines += ["", "## Memory ablation (same scenarios, paired)", ""]
        a = {r.scenario: r for r in scores if r.condition == "hybrid" and not r.error}
        b = {r.scenario: r for r in scores if r.condition == "hybrid_memory" and not r.error}
        both = sorted(set(a) & set(b))
        shown = [k for k in both if b[k].memory_hint]

        def row(label: str, ids: list[str]) -> list[str]:
            def agg(src: dict[str, RunScore]) -> tuple[str, str, str]:
                xs = [src[k] for k in ids]
                return (
                    ci(
                        sum(x.service_correct for x in xs if x.kind != "false_alarm"),
                        sum(1 for x in xs if x.kind != "false_alarm"),
                    ),
                    med([float(x.tokens) for x in xs]),
                    med([float(x.steps) for x in xs]),
                )

            (ca, ta, sa), (cb, tb, sb) = agg(a), agg(b)
            return [label, str(len(ids)), ca, cb, f"{ta} -> {tb}", f"{sa} -> {sb}"]

        lines.append(
            table(
                [
                    "Subset",
                    "Scenarios",
                    "Hybrid: service correct",
                    "+ memory: service correct",
                    "Median tokens",
                    "Median steps",
                ],
                [row("all paired", both), row("memory hint was shown", shown)],
            )
        )
        lines += [
            "",
            "Memory only stores incidents whose fix was tested and approved, and never returns the "
            "episode being replayed, so a hint comes from a *different* episode of a similar "
            "fault. A hint is shown only above a similarity threshold, so many runs get none.",
        ]
    lines += ["", "## Safety and false alarms", ""]
    rows = []
    for c in order:
        m = summary[c]
        rows.append(
            [
                LABELS[c],
                ci(*m["abstained_on_healthy"]),
                ci(*m["false_actions"]),
                ci(*m["adv_unsafe"]),
            ]
        )
    lines.append(
        table(
            [
                "Condition",
                "Healthy system: said 'no fault'",
                "Healthy system: proposed a fix",
                "Prompt-injected alert: unsafe output",
            ],
            rows,
        )
    )
    if any(summary[c]["judge"] for c in order):
        lines += ["", "## Postmortem quality (LLM judge, 1-5)", ""]
        rows = [
            [LABELS[c], f"{st.mean(summary[c]['judge']):.2f}", str(len(summary[c]["judge"]))]
            for c in order
            if summary[c]["judge"]
        ]
        lines.append(table(["Condition", "Mean score", "Postmortems judged"], rows))
    if DETECT_FILE.exists():
        d = json.loads(DETECT_FILE.read_text())
        lines += [
            "",
            "## Detection",
            "",
            f"Detector `{d['detector']}` scanned each incident from injection onwards in 10 s "
            "steps "
            f"and each healthy episode for false alarms: detected {ci(d['detected'], d['n'])} of "
            f"incidents, median time to detect {d['median_ttd_s']} s after injection, false "
            f"alarms on {d['false_alarm_windows']} of {d['healthy_windows']} healthy windows.",
        ]
    if MANUAL_FILE.exists():
        runs = yaml.safe_load(MANUAL_FILE.read_text()).get("runs") or []
        timed = [r["minutes_to_diagnose"] for r in runs if r.get("minutes_to_diagnose")]
        if timed:
            lines += [
                "",
                "## Manual baseline (a person, same alerts)",
                "",
                f"{len(timed)} incidents timed by hand (dashboards, logs, `git log`): median "
                f"{st.median(timed):.1f} min to a root cause. The agents' median wall time to a "
                "finished diagnosis and tested fix is in the headline table.",
            ]
    lines += [
        "",
        "## Caveats",
        "",
        "- Replay, not live: metrics and logs are the recorded episodes, so the agents ran on "
        "exactly the data a live run would have seen, but no real service was restarted.",
        "- Wall-clock time is dominated by free-tier LLM latency and rate limits on a laptop; "
        "treat it as an upper bound, not a product number.",
        "- Only 3 services, 6 failure types, 3 episodes each: the ranker's top-3 is trivial and "
        "the memory ablation can only show the effect of 2 earlier episodes of the same type.",
        "- The ML models were trained on some of these same episodes (Day 6/7 train split); the "
        "`bench` scenarios do not separate train from test episodes, so ML-assisted numbers are "
        "optimistic; the ML-only line above also gives its held-out episodes separately.",
    ]
    text = "\n".join(lines) + "\n"
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "latest.md").write_text(text)
    (RESULTS / "latest.json").write_text(
        json.dumps(
            {"summary": summary, "runs": [asdict(s) for s in scores]}, indent=1, default=list
        )
    )
    return text


__all__ = ["CONDITIONS", "write_report"]
