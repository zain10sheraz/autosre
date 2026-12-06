"""python -m chaos list | inject TYPE | revert [RUN_ID] | status | run TYPE [--duration S]"""

from __future__ import annotations

import argparse
import sys

from .config import load_config
from .engine import ChaosEngine, ChaosError
from .runtime import Runtime
from .truth import RUNS_DIR, active_run, all_runs
from .workdir import Workdir


def build_engine() -> ChaosEngine:
    workdir = Workdir()
    return ChaosEngine(load_config(), workdir, Runtime(workdir))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="chaos", description="AutoSRE chaos engine")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="show failure types")
    inject = sub.add_parser("inject", help="inject a failure and leave it running")
    inject.add_argument("type")
    revert = sub.add_parser("revert", help="revert the active failure (or a given run)")
    revert.add_argument("run_id", nargs="?")
    sub.add_parser("status", help="show the active failure and recent runs")
    run = sub.add_parser("run", help="inject, hold under load, revert")
    run.add_argument("type")
    run.add_argument("--duration", type=int, default=None)
    run.add_argument("--users", type=int, default=None)
    args = parser.parse_args(argv)

    try:
        if args.command == "list":
            for name, spec in load_config().failures.items():
                print(f"{name:20} {spec.target:10} {spec.fix_class:14} {spec.description}")
        elif args.command == "status":
            active = active_run()
            print(f"active: {active.run_id}" if active else "active: none")
            for truth in all_runs()[-5:]:
                state = "ACTIVE" if truth.active else "reverted"
                print(f"  {truth.run_id}  {truth.service:10} {state}")
            print(f"runs dir: {RUNS_DIR}")
        elif args.command == "inject":
            truth = build_engine().inject(args.type)
            print(f"INJECTED {truth.failure_type} on {truth.service} (run {truth.run_id})")
            print(f"truth:   {truth.path()}")
            print("undo:    make chaos-revert")
        elif args.command == "revert":
            truth = build_engine().revert(args.run_id)
            print(f"REVERTED {truth.run_id}")
        elif args.command == "run":
            truth = build_engine().run(args.type, args.duration, args.users)
            print(
                f"RAN {truth.run_id}: {truth.injected_at:%H:%M:%S} -> {truth.reverted_at:%H:%M:%S}"
            )
    except (ChaosError, KeyError, TimeoutError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
