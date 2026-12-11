"""AutoSRE-Bench CLI.

uv run python -m bench run [--conditions hybrid llm_only] [--limit N] [--repeats K] [--no-fix]
uv run python -m bench report            # score saved runs -> bench/results/latest.md
"""

from __future__ import annotations

import argparse
import logging
import re

from dotenv import load_dotenv

from bench.scenario import ROOT, load_scenarios


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run the agents on the scenarios (resumable)")
    r.add_argument("--conditions", nargs="+", default=["llm_only", "hybrid", "hybrid_memory"])
    r.add_argument("--scenarios", help="regex on scenario ids")
    r.add_argument("--limit", type=int)
    r.add_argument("--repeats", type=int, default=1)
    r.add_argument("--no-fix", action="store_true", help="diagnose only")
    sub.add_parser("report", help="score saved runs and write bench/results/latest.md")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    load_dotenv(ROOT / ".env")

    if args.cmd == "run":
        from bench.runner import run_all

        scenarios = load_scenarios()
        if args.scenarios:
            scenarios = [s for s in scenarios if re.search(args.scenarios, s.id)]
        run_all(
            scenarios,
            args.conditions,
            repeats=args.repeats,
            fix=not args.no_fix,
            limit=args.limit,
        )
    else:
        from bench.report import write_report

        print(write_report())


if __name__ == "__main__":
    main()
