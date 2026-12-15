"""Timed manual baseline: how long does a person take to find the root cause?

    make baseline            # needs `make up-all` (Grafana on http://localhost:3000)

For each of N randomly ordered failure types the script injects the fault, waits for it to
develop, then starts a stopwatch and shows the same alert the agents get. Investigate with
Grafana, Loki and `git log` in the production checkout (chaos/workdir/shoplite), then press
Enter and say which service is at fault and why. The fault is reverted afterwards. Results are
appended to bench/baselines/manual.yaml. The failure type is never shown before you answer.
"""

from __future__ import annotations

import argparse
import random
import time
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "bench" / "baselines" / "manual.yaml"
ALERT = "Anomaly detected: the anomaly detector flagged abnormal behaviour; no alert rule fired."


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--n", type=int, default=5)
    p.add_argument("--hold", type=int, default=90, help="seconds the fault develops unobserved")
    p.add_argument("--seed", type=int, default=7)
    args = p.parse_args()
    load_dotenv(ROOT / ".env")

    from chaos.cli import build_engine

    engine = build_engine()
    types = list(engine.config.failures)
    random.Random(args.seed).shuffle(types)
    doc = yaml.safe_load(OUT.read_text()) if OUT.exists() else {}
    runs = (doc or {}).get("runs") or []
    print(
        "\nTimed manual baseline: you play the on-call engineer.\n"
        "  Each round: a hidden fault is injected, you get an alert and a stopwatch, and you find\n"
        "  the guilty service with Grafana (http://localhost:3000, admin/admin), Loki and\n"
        "  `git log` in chaos/workdir/shoplite. Do NOT use AI or look up answers.\n"
        "  Press Ctrl+C only between rounds. Starting the load generator (about 30 s)...\n"
    )
    started_load = engine.runtime.start_load(10)
    print("Ready.")
    try:
        for ftype in types[: args.n]:
            input(f"\n[{len(runs) + 1}] Ready? Press Enter to inject a fault (it stays hidden)... ")
            truth = engine.inject(ftype)
            try:
                print(f"fault is developing ({args.hold}s)... do not look at dashboards yet")
                time.sleep(args.hold)
                print(f"\n*** ALERT: {ALERT}\n*** Clock started. Find the root cause.")
                t0 = time.monotonic()
                input("Press Enter the moment you know the root cause... ")
                minutes = (time.monotonic() - t0) / 60
                prompt = "Which service must change (orders / payments / inventory)? "
                service = input(prompt).strip().lower()
                why = input("In one sentence, why? ").strip()
            finally:
                engine.revert(truth.run_id)
            if minutes < 1.0:
                msg = f"That took only {minutes:.1f} min, not a real investigation. Keep it? [y/N] "
                keep = input(msg)
                if keep.strip().lower() != "y":
                    print("discarded (not saved)")
                    continue
            ok = service == truth.service
            runs.append(
                {
                    "failure_type": ftype,
                    "minutes_to_diagnose": round(minutes, 1),
                    "service_correct": ok,
                    "answer": f"{service}: {why}",
                    "true_service": truth.service,
                }
            )
            OUT.parent.mkdir(parents=True, exist_ok=True)
            OUT.write_text(yaml.safe_dump({"runs": runs}, sort_keys=False))
            print(f"{'correct' if ok else 'WRONG'} (was {truth.service}); {minutes:.1f} min")
    finally:
        if started_load:
            engine.runtime.stop_load()


if __name__ == "__main__":
    main()
