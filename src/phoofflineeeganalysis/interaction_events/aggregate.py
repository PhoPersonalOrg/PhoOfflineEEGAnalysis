"""Stitch same-day interaction segments (including ``_segNNN`` splits) before detection."""

from __future__ import annotations

from typing import Any, Dict

import pandas as pd

from phoofflineeeganalysis.behavior_video.timeutils import local_days_spanned
from phoofflineeeganalysis.interaction_events.intervals import merge_adjacent_same_label
from phoofflineeeganalysis.interaction_events.parse import load_jsonl


def load_day_events(paths: list, tz_name: str) -> Dict[str, pd.DataFrame]:
    """Group JSONL rows by the local calendar day of ``wall_clock_unix``."""
    events = load_jsonl(paths)
    grouped: Dict[str, list] = {}
    if events.empty:
        return {}
    for rec in events.to_dict(orient="records"):
        stamp = rec.get("wall_clock_unix")
        if stamp is None or pd.isna(stamp):
            continue
        days = local_days_spanned(float(stamp), float(stamp) + 1e-3, tz_name=tz_name)
        if not days:
            continue
        key = days[0].isoformat()
        grouped.setdefault(key, []).append(rec)
    ## END for rec in events.to_dict(orient="records")...

    return {day: pd.DataFrame(rows).sort_values("wall_clock_unix", kind="stable").reset_index(drop=True) for day, rows in grouped.items()}


def stitch_focus_intervals(intervals: pd.DataFrame, max_gap_s: float) -> pd.DataFrame:
    return merge_adjacent_same_label(intervals, "app_focus", max_gap_s)


def summarize_day(intervals: pd.DataFrame, n_events: int, n_logs: int) -> Dict[str, Any]:
    by_detector: Dict[str, int] = {}
    if intervals is not None and not intervals.empty and "detector_id" in intervals.columns:
        by_detector = {str(k): int(v) for k, v in intervals["detector_id"].value_counts().items()}
    return {"n_events": int(n_events), "n_logs": int(n_logs), "n_intervals": int(0 if intervals is None else len(intervals)), "intervals_by_detector": by_detector}


__all__ = ["load_day_events", "stitch_focus_intervals", "summarize_day"]
