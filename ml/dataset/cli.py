"""python -m ml.dataset plan | status | collect [--only ID ...] [--force] | windows | validate"""

from __future__ import annotations

import argparse
import json
import logging
import sys

from chaos.config import load_config as load_chaos
from chaos.engine import ChaosEngine
from chaos.runtime import Runtime
from chaos.workdir import Workdir

from .adapters import ChaosAdapter, DockerLoad
from .collect import Collector, is_complete
from .config import RAW_DIR, load_config
from .episodes import plan_episodes
from .sources import LokiClient, PromClient


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ml.dataset")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("plan", help="list the planned episodes")
    sub.add_parser("status", help="which episodes are already collected")
    sub.add_parser("validate", help="check each fault is visible in its expected metrics")
    sub.add_parser("windows", help="build labelled windows from data/raw into data/processed")
    collect = sub.add_parser("collect", help="record episodes from the live stack")
    collect.add_argument("--only", nargs="*", help="episode ids, e.g. memory_leak-01")
    collect.add_argument("--force", action="store_true", help="redo completed episodes")
    args = parser.parse_args(argv)

    if args.command == "validate":
        from .validate import render, validate_raw

        cfg = load_config()
        checks = validate_raw(RAW_DIR, cfg)
        print(render(checks, cfg))
        return 0 if checks and all(c.ok for c in checks) else 1

    if args.command == "windows":
        from .windows import run

        print(json.dumps(run(), indent=2, sort_keys=True))
        return 0

    cfg, chaos_cfg = load_config(), load_chaos()
    episodes = plan_episodes(cfg, chaos_cfg)
    if args.command in ("plan", "status"):
        total = 0.0
        for ep in episodes:
            c = cfg.collect
            secs = (
                c.pre_seconds + c.hold_for(ep.failure_type or "") + c.post_seconds + 90
                if ep.kind == "chaos"
                else c.normal_seconds
            )
            total += secs + c.cooldown_seconds
            done = "done" if is_complete(RAW_DIR / ep.id) else "todo"
            print(f"{ep.id:26} {ep.split:6} users={ep.users:<3} ~{secs:>3}s  {done}")
        print(f"{len(episodes)} episodes, about {total / 60:.0f} min in total")
        return 0

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    workdir = Workdir()
    runtime = Runtime(workdir)
    engine = ChaosEngine(chaos_cfg, workdir, runtime)
    collector = Collector(
        cfg,
        RAW_DIR,
        ChaosAdapter(engine),
        DockerLoad(runtime),
        PromClient(cfg.endpoints.prometheus),
        LokiClient(cfg.endpoints.loki),
    )
    report = collector.collect_all(episodes, set(args.only or []) or None, args.force)
    print(f"done={len(report.done)} skipped={len(report.skipped)} failed={len(report.failed)}")
    for ep_id, reason in report.failed.items():
        print(f"  FAILED {ep_id}: {reason}")
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
