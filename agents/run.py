"""Run the agents against the live stack.

    uv run python -m agents.run                         # investigate whatever is wrong right now
    uv run python -m agents.run --chaos memory_leak     # inject a fault, investigate, revert, score
    uv run python -m agents.run --chaos bad_config --no-ml   # LLM-only ablation

Needs `make up-all` (Prometheus, Loki, ShopLite) and `make rca-eval` (the ranker).
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from agents.state import Alert, IncidentState
from agents.wiring import build_runtime

ROOT = Path(__file__).resolve().parents[1]
log = logging.getLogger("autosre.agents.run")


def firing_alerts(prom: Any) -> list[dict[str, str]]:
    resp = prom.http.get(
        f"{prom.base}/api/v1/query", params={"query": 'ALERTS{alertstate="firing"}'}
    )
    resp.raise_for_status()
    return [r["metric"] for r in resp.json()["data"]["result"]]


def make_alert(prom: Any, as_of: float) -> Alert:
    firing = firing_alerts(prom)
    if firing:
        names = sorted(
            {f"{a.get('alertname')} on {a.get('service') or a.get('job') or '?'}" for a in firing}
        )
        title, desc = "Prometheus alerts firing", "; ".join(names)
    else:
        title = "Anomaly detected"
        desc = "The anomaly detector flagged abnormal behaviour; no alert rule has fired."
    return Alert(id=f"inc-{int(as_of)}", title=title, description=desc, fired_at=as_of, as_of=as_of)


def render(state: IncidentState) -> str:
    d = state.diagnosis
    u = state.usage
    out = [
        f"status: {state.status}   steps: {state.steps}   LLM calls: {u.llm_calls}   "
        f"tokens: {u.prompt_tokens + u.completion_tokens}   cost: ${u.cost_usd:.4f}"
    ]
    if t := state.triage:
        out.append(f"triage: {t.severity} suspects={t.suspected_services} :: {t.hypothesis}")
    for c in state.tool_calls:
        out.append(f"  [{c.id}] {c.tool}({json.dumps(c.args)}){' ERROR' if c.error else ''}")
    if d:
        out += [
            f"DIAGNOSIS  service={d.root_cause_service}  fix={d.fix_class}  "
            f"confidence={d.confidence}  ref={d.suspected_change_ref}",
            f"  summary:   {d.summary}",
            f"  mechanism: {d.mechanism}",
            *[f"  evidence:  {e}" for e in d.evidence],
        ]
    if state.error:
        out.append(f"error: {state.error}")
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--chaos", help="failure type to inject (see `make chaos`)")
    parser.add_argument("--hold", type=int, default=120, help="seconds to let the fault develop")
    parser.add_argument("--no-ml", action="store_true", help="LLM-only: no ranker hint or tool")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    load_dotenv(ROOT / ".env")

    runtime = build_runtime(use_ml=False if args.no_ml else None)
    prom = runtime.ctx.prom
    if not args.chaos:
        print(render(runtime.investigate(make_alert(prom, time.time() - 5))))
        return

    from chaos.cli import build_engine

    engine = build_engine()
    started_load = engine.runtime.start_load(10)
    truth = engine.inject(args.chaos)
    try:
        log.info(
            "injected %s into %s; letting it develop for %ss", args.chaos, truth.service, args.hold
        )
        time.sleep(args.hold)
        as_of = time.time() - 5
        alert = make_alert(prom, as_of)
        log.info("alert: %s -- %s", alert.title, alert.description)
        state = runtime.investigate(alert)
    finally:
        engine.revert(truth.run_id)
        if started_load:
            engine.runtime.stop_load()

    d = state.diagnosis
    verdict = {
        "run_id": truth.run_id,
        "failure_type": truth.failure_type,
        "true_service": truth.service,
        "true_fix_class": truth.fix_class,
        "true_cause": truth.cause,
        "service_correct": bool(d and d.root_cause_service == truth.service),
        "fix_class_correct": bool(d and d.fix_class == truth.fix_class),
        "ref_correct": bool(d and truth.deploy_ref and d.suspected_change_ref == truth.deploy_ref),
        "seconds_to_diagnosis": round(time.time() - as_of, 1),
        "ml": not args.no_ml,
    }
    out_dir = ROOT / "bench" / "runs" / truth.run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "diagnosis.json").write_text(
        json.dumps({"verdict": verdict, "state": json.loads(state.model_dump_json())}, indent=2)
        + "\n"
    )
    print(render(state))
    print("\nGROUND TRUTH:", truth.cause)
    print("VERDICT:", json.dumps(verdict, indent=2))


if __name__ == "__main__":
    main()
