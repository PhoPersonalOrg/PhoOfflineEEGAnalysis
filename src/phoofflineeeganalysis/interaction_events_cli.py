"""CLI for interaction-event analyses of cataloged JSONL logs.

Usage:
    pho-interaction-events --list-detectors
    pho-interaction-events --day 2026-12-11
    pho-interaction-events --since 2026-12-01 --until 2026-12-11
    pho-interaction-events --log "C:/.../interaction_2026-12-11_08-08-37.jsonl" --force
"""

from __future__ import annotations

import argparse
import json
from datetime import timedelta
from pathlib import Path
from typing import List, Optional

from phoofflineeeganalysis.behavior_video.timeutils import parse_day


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pho-interaction-events", description="Detect app focus, window lifecycle, UI actions, and rapid switching from interaction-event JSONL logs.")
    parser.add_argument("--day", action="append", default=[], help="Local day YYYY-MM-DD (repeatable)")
    parser.add_argument("--since", default=None, help="First local day YYYY-MM-DD (inclusive)")
    parser.add_argument("--until", default=None, help="Last local day YYYY-MM-DD (inclusive; default: --since)")
    parser.add_argument("--log", action="append", default=[], help="JSONL log path (repeatable)")
    parser.add_argument("--force", action="store_true", help="Recompute even when a day parquet already exists")
    parser.add_argument("--summary", action="store_true", help="Print stored day summaries instead of computing")
    parser.add_argument("--list-detectors", action="store_true", help="List registered detectors")
    parser.add_argument("--recipe-json", type=Path, default=None, help="JSON file with interaction_recipe overrides")
    parser.add_argument("--config", type=Path, default=None, help="paths.yaml override")
    return parser


def _days_from_args(args: argparse.Namespace) -> List[str]:
    days = [parse_day(d).isoformat() for d in args.day]
    if args.since:
        start = parse_day(args.since)
        end = parse_day(args.until) if args.until else start
        cur = start
        while cur <= end:
            days.append(cur.isoformat())
            cur += timedelta(days=1)
    return sorted(set(days))


def cmd_list() -> int:
    from phoofflineeeganalysis.interaction_events.detectors import get_detector, registered_detector_ids

    print("Detectors:")
    for did in registered_detector_ids():
        det = get_detector(did)
        print(f"  {did:<24} v{det.version}  {det.description}")
    ## END for did in registered_detector_ids()...

    return 0


def main(argv: Optional[list] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.list_detectors:
        return cmd_list()

    from phoofflineeeganalysis.offline_data_manager.service import OfflineDataManagerService

    overrides = {}
    if args.recipe_json is not None:
        overrides = json.loads(Path(args.recipe_json).read_text(encoding="utf-8"))
    service = OfflineDataManagerService(config_yaml=args.config)
    days = _days_from_args(args)
    if args.summary:
        for day in days:
            loaded = service.load_interaction_day(day)
            print(f"{day}: {json.dumps(loaded.get('summary') or {}, default=str)}")
        ## END for day in days...

        return 0
    if args.log:
        results = service.compute_interaction_logs(args.log, force=bool(args.force), **overrides)
    elif days:
        results = service.compute_interaction_days(days, force=bool(args.force), **overrides)
    else:
        parser.error("Pass --day, --since, or --log")
        return 2
    for day, result in results.items():
        print(f"{day}: status={result.status} logs={result.n_logs} events={result.n_events} intervals={len(result.intervals)} dir={result.day_dir}")
    ## END for day, result in results.items()...

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
