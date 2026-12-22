"""Convert PhoPyMNEHelper screen-graph outputs into the day-parquet schema used by the timeline."""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

import numpy as np
import pandas as pd

from phoofflineeeganalysis.behavior_video.intervals import empty_intervals_df, empty_timeseries_df, make_intervals_df, make_timeseries_df

SCREEN_IDLE_ID = "screen_idle"
SCREEN_SCENE_CHANGES_ID = "screen_scene_changes"
SCREEN_ACTIVITY_RATE_ID = "screen_activity_rate"
SCREEN_FRUSTRATION_ID = "screen_frustration_score"
EVENT_DISPLAY_SEC = 1.0
EVENT_COLUMNS: List[str] = ["t_unix", "label", "detector_id", "score", "video_path", "extra_json"]
ACTIVITY_SERIES: Sequence[str] = ("activity_level", "active_sec_frac", "scene_changes_per_min", "toggles_per_min")


def empty_events_df() -> pd.DataFrame:
    return pd.DataFrame({"t_unix": pd.Series(dtype="float64"), "label": pd.Series(dtype="object"), "detector_id": pd.Series(dtype="object"), "score": pd.Series(dtype="float64"), "video_path": pd.Series(dtype="object"), "extra_json": pd.Series(dtype="object")})[EVENT_COLUMNS]


def _json_default(obj: Any) -> Any:
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        return None if np.isnan(obj) else float(obj)
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    return str(obj)


def graph_intervals_to_day_df(intervals_df: Optional[pd.DataFrame], detector_id: str) -> pd.DataFrame:
    """Map graph ``t_start``/``t_end`` Unix intervals onto the behavior/interaction day schema."""
    if intervals_df is None or len(intervals_df) == 0:
        return empty_intervals_df()
    records = []
    for row in intervals_df.itertuples(index=False):
        start = float(getattr(row, "t_start"))
        end = float(getattr(row, "t_end"))
        score = getattr(row, "score", np.nan)
        video_path = getattr(row, "video_file_path", None)
        records.append({"start_unix": start, "end_unix": end, "label": str(getattr(row, "label")), "confidence": float(score) if score is not None and np.isfinite(score) else np.nan, "video_path": None if video_path is None or (isinstance(video_path, float) and np.isnan(video_path)) else str(video_path), "meta": {"monitor": getattr(row, "monitor", None)}})
    ## END for row in intervals_df.itertuples(index=False)...

    return make_intervals_df(records, detector_id)


def graph_events_to_day_df(events_df: Optional[pd.DataFrame], detector_id: str = SCREEN_SCENE_CHANGES_ID) -> pd.DataFrame:
    if events_df is None or len(events_df) == 0:
        return empty_events_df()
    rows = []
    for row in events_df.itertuples(index=False):
        extra = getattr(row, "extra", None)
        if extra is None or (isinstance(extra, float) and np.isnan(extra)):
            extra_json = "{}"
        elif isinstance(extra, str):
            extra_json = extra
        else:
            extra_json = json.dumps(extra, default=_json_default, sort_keys=True)
        video_path = getattr(row, "video_file_path", None)
        score = getattr(row, "score", np.nan)
        rows.append({"t_unix": float(getattr(row, "t")), "label": str(getattr(row, "label")), "detector_id": detector_id, "score": float(score) if score is not None and np.isfinite(score) else np.nan, "video_path": None if video_path is None else str(video_path), "extra_json": extra_json})
    ## END for row in events_df.itertuples(index=False)...

    return pd.DataFrame(rows)[EVENT_COLUMNS].sort_values("t_unix", kind="stable").reset_index(drop=True)


def events_to_display_intervals(events_df: Optional[pd.DataFrame], display_sec: float = EVENT_DISPLAY_SEC) -> pd.DataFrame:
    """Give instantaneous window events a fixed display width so they render as interval-strip ticks."""
    if events_df is None or len(events_df) == 0:
        return empty_intervals_df()
    records = []
    for row in events_df.itertuples(index=False):
        t = float(getattr(row, "t_unix"))
        score = getattr(row, "score", np.nan)
        records.append({"start_unix": t, "end_unix": t + float(display_sec), "label": str(getattr(row, "label")), "confidence": float(score) if score is not None and np.isfinite(score) else np.nan, "video_path": getattr(row, "video_path", None), "meta": {}})
    ## END for row in events_df.itertuples(index=False)...

    detector_id = str(events_df["detector_id"].iloc[0]) if "detector_id" in events_df.columns else SCREEN_SCENE_CHANGES_ID
    return make_intervals_df(records, detector_id)


def activity_bins_to_timeseries(bins_df: Optional[pd.DataFrame], detector_id: str = SCREEN_ACTIVITY_RATE_ID) -> pd.DataFrame:
    if bins_df is None or len(bins_df) == 0 or "t" not in bins_df.columns:
        return empty_timeseries_df()
    series = {name: pd.to_numeric(bins_df[name], errors="coerce").to_numpy(dtype=float) for name in ACTIVITY_SERIES if name in bins_df.columns}
    return make_timeseries_df(pd.to_numeric(bins_df["t"], errors="coerce").to_numpy(dtype=float), series, detector_id)


def convert_graph_results(results: Mapping[str, Any], monitor: Optional[int] = None) -> Dict[str, pd.DataFrame]:
    """Return ``intervals``, ``events``, and ``timeseries`` day tables for one graph run."""
    interval_parts: List[pd.DataFrame] = []
    idle = (results or {}).get(SCREEN_IDLE_ID) or {}
    idle_df = idle.get("intervals_df") if isinstance(idle, Mapping) else None
    if idle_df is not None and len(idle_df) > 0 and monitor is not None:
        idle_df = idle_df.copy()
        idle_df["monitor"] = int(monitor)
    interval_parts.append(graph_intervals_to_day_df(idle_df, SCREEN_IDLE_ID))

    frustration = (results or {}).get(SCREEN_FRUSTRATION_ID) or {}
    fr_df = frustration.get("intervals_df") if isinstance(frustration, Mapping) else None
    if fr_df is not None and len(fr_df) > 0 and monitor is not None:
        fr_df = fr_df.copy()
        fr_df["monitor"] = int(monitor)
    interval_parts.append(graph_intervals_to_day_df(fr_df, SCREEN_FRUSTRATION_ID))

    scenes = (results or {}).get(SCREEN_SCENE_CHANGES_ID) or {}
    events_df = graph_events_to_day_df(scenes.get("events_df") if isinstance(scenes, Mapping) else None)
    interval_parts.append(events_to_display_intervals(events_df))

    activity = (results or {}).get(SCREEN_ACTIVITY_RATE_ID) or {}
    timeseries = activity_bins_to_timeseries(activity.get("bins_df") if isinstance(activity, Mapping) else None)

    nonempty = [df for df in interval_parts if df is not None and len(df) > 0]
    intervals = pd.concat(nonempty, ignore_index=True) if nonempty else empty_intervals_df()
    if len(intervals) > 0:
        intervals = intervals.sort_values(["start_unix", "detector_id"], kind="stable").reset_index(drop=True)
    return {"intervals": intervals, "events": events_df, "timeseries": timeseries}


def concat_day_tables(parts: Iterable[Mapping[str, pd.DataFrame]]) -> Dict[str, pd.DataFrame]:
    interval_parts, event_parts, series_parts = [], [], []
    for part in parts:
        if part.get("intervals") is not None and len(part["intervals"]) > 0:
            interval_parts.append(part["intervals"])
        if part.get("events") is not None and len(part["events"]) > 0:
            event_parts.append(part["events"])
        if part.get("timeseries") is not None and len(part["timeseries"]) > 0:
            series_parts.append(part["timeseries"])
    ## END for part in parts...

    intervals = pd.concat(interval_parts, ignore_index=True) if interval_parts else empty_intervals_df()
    events = pd.concat(event_parts, ignore_index=True) if event_parts else empty_events_df()
    timeseries = pd.concat(series_parts, ignore_index=True) if series_parts else empty_timeseries_df()
    if len(intervals) > 0:
        intervals = intervals.sort_values(["start_unix", "detector_id"], kind="stable").reset_index(drop=True)
    if len(events) > 0:
        events = events.sort_values("t_unix", kind="stable").reset_index(drop=True)
    return {"intervals": intervals, "events": events, "timeseries": timeseries}


__all__ = ["ACTIVITY_SERIES", "EVENT_COLUMNS", "EVENT_DISPLAY_SEC", "SCREEN_ACTIVITY_RATE_ID", "SCREEN_FRUSTRATION_ID", "SCREEN_IDLE_ID", "SCREEN_SCENE_CHANGES_ID", "activity_bins_to_timeseries", "concat_day_tables", "convert_graph_results", "empty_events_df", "events_to_display_intervals", "graph_events_to_day_df", "graph_intervals_to_day_df"]
