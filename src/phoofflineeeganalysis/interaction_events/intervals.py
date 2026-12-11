"""Interval helpers for interaction detectors. Schema matches behavior ``INTERVAL_COLUMNS``."""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional

import pandas as pd

from phoofflineeeganalysis.behavior_video.intervals import INTERVAL_COLUMNS, TIMESERIES_COLUMNS, empty_intervals_df, empty_timeseries_df, make_intervals_df, make_timeseries_df


def point_interval_records(events: pd.DataFrame, event_types: Iterable[str], label_for, point_duration_s: float) -> List[Dict[str, Any]]:
    """One short interval per matching event, starting at ``wall_clock_unix``."""
    wanted = set(event_types)
    rows: List[Dict[str, Any]] = []
    if events is None or events.empty:
        return rows
    duration = max(0.05, float(point_duration_s))
    for rec in events.itertuples(index=False):
        if str(getattr(rec, "event_type", "") or "") not in wanted:
            continue
        stamp = getattr(rec, "wall_clock_unix", None)
        if stamp is None or pd.isna(stamp):
            continue
        start = float(stamp)
        source = getattr(rec, "source_path", None)
        rows.append({
            "start_unix": start,
            "end_unix": start + duration,
            "label": str(label_for(rec)),
            "video_path": source,
            "confidence": 1.0,
            "meta": {
                "source_path": source,
                "event_type": getattr(rec, "event_type", None),
                "summary": getattr(rec, "summary", None),
                "process_name": getattr(rec, "process_name", None),
                "window_title": getattr(rec, "window_title", None),
                "path": getattr(rec, "path", None),
            },
        })
    ## END for rec in events.itertuples(index=False)...

    return rows


def merge_adjacent_same_label(intervals: pd.DataFrame, detector_id: str, max_gap_s: float) -> pd.DataFrame:
    """Merge same-label intervals from *detector_id* when the gap is at most ``max_gap_s`` (cross-file stitch)."""
    if intervals is None or intervals.empty or "detector_id" not in intervals.columns:
        return intervals if intervals is not None else empty_intervals_df()
    keep = intervals.loc[intervals["detector_id"].astype(str) != detector_id].copy()
    sub = intervals.loc[intervals["detector_id"].astype(str) == detector_id].sort_values("start_unix", kind="stable")
    if sub.empty:
        return intervals
    merged: List[Mapping[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    for rec in sub.to_dict(orient="records"):
        if current is None:
            current = dict(rec)
            continue
        gap = float(rec["start_unix"]) - float(current["end_unix"])
        same = str(rec.get("label")) == str(current.get("label"))
        if same and gap <= float(max_gap_s):
            current["end_unix"] = max(float(current["end_unix"]), float(rec["end_unix"]))
            current["duration_s"] = float(current["end_unix"]) - float(current["start_unix"])
        else:
            merged.append(current)
            current = dict(rec)
    ## END for rec in sub.to_dict(orient="records")...

    if current is not None:
        merged.append(current)
    merged_df = pd.DataFrame(merged)
    if merged_df.empty:
        return keep.reset_index(drop=True) if not keep.empty else empty_intervals_df()
    out = pd.concat([keep, merged_df], ignore_index=True)
    return out.sort_values(["start_unix", "detector_id"], kind="stable").reset_index(drop=True)


__all__ = [
    "INTERVAL_COLUMNS",
    "TIMESERIES_COLUMNS",
    "empty_intervals_df",
    "empty_timeseries_df",
    "make_intervals_df",
    "make_timeseries_df",
    "point_interval_records",
    "merge_adjacent_same_label",
]
