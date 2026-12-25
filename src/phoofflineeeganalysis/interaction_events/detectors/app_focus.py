"""Focus intervals between consecutive ``focus_changed`` events."""

from __future__ import annotations

from typing import Any, Mapping

import pandas as pd

from phoofflineeeganalysis.interaction_events.detectors.base import DetectorOutput, InteractionDetector, register_detector
from phoofflineeeganalysis.interaction_events.intervals import make_intervals_df


def _label(row: Mapping[str, Any]) -> str:
    process = str(row.get("process_name") or "").strip()
    title = str(row.get("window_title") or "").strip()
    if process and title:
        return f"{process} | {title}"
    return process or title or "focus"


@register_detector
class AppFocusDetector(InteractionDetector):
    id = "app_focus"
    version = "1"
    description = "Intervals of foreground focus between focus changes (and session stop)."
    default_params = {"min_duration_s": 0.2, "tail_s": 1.0}


    def detect(self, events: pd.DataFrame, params: Mapping[str, Any], upstream: Mapping[str, DetectorOutput]) -> DetectorOutput:
        if events is None or events.empty:
            return DetectorOutput()
        focus = events.loc[events["event_type"].astype(str) == "focus_changed"].sort_values("wall_clock_unix", kind="stable")
        stops = events.loc[events["event_type"].astype(str) == "session_stop"]["wall_clock_unix"].dropna()
        session_end = float(stops.max()) if len(stops) else None
        records = []
        rows = focus.to_dict(orient="records")
        min_dur = float(params.get("min_duration_s", 0.2))
        tail = float(params.get("tail_s", 1.0))
        for i, row in enumerate(rows):
            start = row.get("wall_clock_unix")
            if start is None or pd.isna(start):
                continue
            start_f = float(start)
            if i + 1 < len(rows) and rows[i + 1].get("wall_clock_unix") is not None and not pd.isna(rows[i + 1]["wall_clock_unix"]):
                end_f = float(rows[i + 1]["wall_clock_unix"])
            elif session_end is not None and session_end > start_f:
                end_f = session_end
            else:
                end_f = start_f + tail
            if end_f - start_f < min_dur:
                end_f = start_f + min_dur
            records.append({
                "start_unix": start_f,
                "end_unix": end_f,
                "label": _label(row),
                "video_path": row.get("source_path"),
                "confidence": 1.0,
                "meta": {"source_path": row.get("source_path"), "process_name": row.get("process_name"), "window_title": row.get("window_title"), "summary": row.get("summary")},
            })
        ## END for i, row in enumerate(rows)...

        return DetectorOutput(intervals=make_intervals_df(records, self.id))
