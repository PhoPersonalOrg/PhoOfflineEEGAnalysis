"""Point intervals for window open / close / minimize / restore."""

from __future__ import annotations

from typing import Any, Mapping

import pandas as pd

from phoofflineeeganalysis.interaction_events.detectors.base import DetectorOutput, InteractionDetector, register_detector
from phoofflineeeganalysis.interaction_events.intervals import make_intervals_df, point_interval_records

_TYPES = ("window_opened", "window_closed", "window_minimized", "window_restored")


def _label(rec: Any) -> str:
    kind = str(getattr(rec, "event_type", "") or "window")
    title = str(getattr(rec, "window_title", "") or getattr(rec, "process_name", "") or "").strip()
    return f"{kind}: {title}" if title else kind


@register_detector
class WindowLifecycleDetector(InteractionDetector):
    id = "window_lifecycle"
    version = "1"
    description = "Short intervals for window open, close, minimize, and restore."
    default_params = {"point_duration_s": 1.0}


    def detect(self, events: pd.DataFrame, params: Mapping[str, Any], upstream: Mapping[str, DetectorOutput]) -> DetectorOutput:
        records = point_interval_records(events, _TYPES, _label, float(params.get("point_duration_s", 1.0)))
        return DetectorOutput(intervals=make_intervals_df(records, self.id))
