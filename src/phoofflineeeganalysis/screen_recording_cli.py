"""CLI for ddagrab desktop screen-recording analyses.

Usage:
    pho-screen-recording --list-detectors
    pho-screen-recording --day 2026-12-21
    pho-screen-recording --since 2026-12-01 --until 2026-12-11
    pho-screen-recording --video "C:/.../2026-12-21_09-00-00_mon0.mkv" --force
"""

from __future__ import annotations

import argparse
import json
from datetime import timedelta
from pathlib import Path
from typing import List, Optional

from phoofflineeeganalysis.behavior_video.timeutils import parse_day


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pho-screen-recording", description="Detect idle, window events, activity, and frustration heuristics in continuous_video_recorder desktop MKVs.")
    parser.add_argument("--day", action="append", default=[], help="Local day YYYY-MM-DD (repeatable)")
    parser.add_argument("--since", default=None, help="First local day YYYY-MM-DD (inclusive)")
    parser.add_argument("--until", default=None, help="Last local day YYYY-MM-DD (inclusive; default: --since)")
    parser.add_argument("--video", action="append", default=[], help="Desktop MKV path (repeatable)")
    parser.add_argument("--force", action="store_true", help="Recompute even when a day parquet already exists")
    parser.add_argument("--summary", action="store_true", help="Print stored day summaries instead of computing")
    parser.add_argument("--list-detectors", action="store_true", help="List registered screen-recording nodes")
    parser.add_argument("--recipe-json", type=Path, default=None, help="JSON file with screen_recipe overrides")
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
    from phoofflineeeganalysis.screen_recording.pipeline import SCREEN_DETECTOR_IDS

    print("Detectors:")
    for did in SCREEN_DETECTOR_IDS:
        print(f"  {did}")
    ## END for did in SCREEN_DETECTOR_IDS...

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
            loaded = service.load_screen_day(day)
            print(f"{day}: {json.dumps(loaded.get('summary') or {}, default=str)}")
        ## END for day in days...

        return 0
    if args.video:
        results = service.compute_screen_videos(args.video, force=bool(args.force), **overrides)
    elif days:
        results = service.compute_screen_days(days, force=bool(args.force), **overrides)
    else:
        parser.error("Pass --day, --since, or --video")
        return 2
    for day, result in results.items():
        print(f"{day}: status={result.status} videos={result.n_videos} events={result.n_events} intervals={len(result.intervals)} dir={result.day_dir}")
    ## END for day, result in results.items()...

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
