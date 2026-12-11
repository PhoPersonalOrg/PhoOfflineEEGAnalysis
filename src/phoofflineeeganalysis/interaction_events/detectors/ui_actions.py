"""Point intervals for control invokes, menus, and file-path signals."""

from __future__ import annotations

from typing import Any, Mapping

import pandas as pd

from phoofflineeeganalysis.interaction_events.detectors.base import DetectorOutput, InteractionDetector, register_detector
from phoofflineeeganalysis.interaction_events.intervals import make_intervals_df, point_interval_records

_TYPES = ("control_invoked", "menu_opened", "file_path")


def _label(rec: Any) -> str:
    kind = str(getattr(rec, "event_type", "") or "ui")
    if kind == "file_path":
        target = str(getattr(rec, "path", "") or getattr(rec, "summary", "") or "").strip()
    elif kind == "control_invoked":
        target = str(getattr(rec, "control_name", "") or getattr(rec, "summary", "") or "").strip()
    else:
        target = str(getattr(rec, "summary", "") or getattr(rec, "window_title", "") or "").strip()
    return f"{kind}: {target}" if target else kind


@register_detector
class UiActionsDetector(InteractionDetector):
    id = "ui_actions"
    version = "1"
    description = "Point events for control invokes, menus, and file paths."
    default_params = {"point_duration_s": 1.0}


    def detect(self, events: pd.DataFrame, params: Mapping[str, Any], upstream: Mapping[str, DetectorOutput]) -> DetectorOutput:
        records = point_interval_records(events, _TYPES, _label, float(params.get("point_duration_s", 1.0)))
        return DetectorOutput(intervals=make_intervals_df(records, self.id))
