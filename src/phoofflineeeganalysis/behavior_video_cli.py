"""CLI for behavior analyses of cataloged webcam videos.

Usage:
    pho-behavior-video --list-detectors
    pho-behavior-video --day 2026-12-07
    pho-behavior-video --since 2026-12-01 --until 2026-12-07 --detectors-only
    pho-behavior-video --video "H:/ScreenRecordings/REC_continuous_video_recorder/CAM_2026-12-07T140903.mkv" --force
    pho-behavior-video --day 2026-12-07 --summary
"""

from __future__ import annotations

import argparse
import json
from datetime import timedelta
from pathlib import Path
from typing import List, Optional

from phoofflineeeganalysis.behavior_video.timeutils import parse_day


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pho-behavior-video", description="Detect presence, movement, drinking and medication-taking candidates in webcam recordings.")
    parser.add_argument("--day", action="append", default=[], help="Local day YYYY-MM-DD (repeatable)")
    parser.add_argument("--since", default=None, help="First local day YYYY-MM-DD (inclusive)")
    parser.add_argument("--until", default=None, help="Last local day YYYY-MM-DD (inclusive; default: --since)")
    parser.add_argument("--video", action="append", default=[], help="Cataloged video path (repeatable)")
    parser.add_argument("--force", action="store_true", help="Recompute features even when cached")
    parser.add_argument("--detectors-only", action="store_true", help="Only re-run detectors on cached features (no model inference)")
    parser.add_argument("--summary", action="store_true", help="Print stored day summaries instead of computing")
    parser.add_argument("--list-detectors", action="store_true", help="List registered extractors and detectors")
    parser.add_argument("--sample-fps", type=float, default=None, help="Override behavior_recipe sample_fps")
    parser.add_argument("--max-duration-s", type=float, default=None, help="Only process the first N seconds of each video (preview)")
    parser.add_argument("--device", default=None, help="'auto' (default), 'cpu', or e.g. 'cuda:0'")
    parser.add_argument("--recipe-json", type=Path, default=None, help="JSON file with behavior_recipe overrides")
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
    from phoofflineeeganalysis.behavior_video.detectors import get_detector, registered_detector_ids
    from phoofflineeeganalysis.behavior_video.extractors import get_extractor, registered_extractor_ids

    print("Extractors:")
    for eid in registered_extractor_ids():
        ext = get_extractor(eid)
        print(f"  {eid:<24} v{ext.version}  available={ext.is_available()}  {ext.description}")
    ## END for eid in registered_extractor_ids()...

    print("Detectors:")
    for did in registered_detector_ids():
        det = get_detector(did)
        print(f"  {did:<24} v{det.version}  needs={list(det.requires_extractors) + list(det.requires_detectors)}  {det.description}")
    ## END for did in registered_detector_ids()...

    return 0


def main(argv: Optional[list] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.list_detectors:
        return cmd_list()

    from phoofflineeeganalysis.offline_data_manager.service import OfflineDataManagerService

    service = OfflineDataManagerService(config_yaml=args.config)
    days = _days_from_args(args)
    if args.summary:
        for day in days:
            payload = service.load_behavior_day(day)
            print(f"{day}: {json.dumps(payload['summary'], default=str)}")
        ## END for day in days...

        return 0

    overrides = json.loads(args.recipe_json.read_text(encoding="utf-8")) if args.recipe_json else {}
    if args.sample_fps is not None:
        overrides["sample_fps"] = args.sample_fps
    if args.max_duration_s is not None:
        overrides["max_duration_s"] = args.max_duration_s
    if args.device is not None:
        overrides["device"] = args.device

    def _progress(message: str, **_kwargs) -> None:
        print(message, flush=True)

    if args.video:
        result = service.compute_behavior_videos(args.video, progress=_progress, force=args.force, detectors_only=args.detectors_only, **overrides)
        for res in result["videos"]:
            print(f"  {Path(res.video_path).name}: {res.status} frames={res.n_frames} computed={res.computed_extractors} {res.error or ''}")
        ## END for res in result["videos"]...

        day_results = result["days"]
    elif days:
        day_results = service.compute_behavior_days(days, progress=_progress, force=args.force, detectors_only=args.detectors_only, **overrides)["days"]
    else:
        parser.error("Specify --day/--since, --video, --summary or --list-detectors")
        return 2
    for day, res in day_results.items():
        print(f"{day}: status={res.status} videos={res.n_videos} intervals={len(res.intervals)} summary={json.dumps(res.summary, default=str)}")
        for did, err in res.detector_errors.items():
            print(f"    detector {did}: {err.strip().splitlines()[-1] if err else ''}")
        ## END for did, err in res.detector_errors.items()...

    ## END for day, res in day_results.items()...

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
