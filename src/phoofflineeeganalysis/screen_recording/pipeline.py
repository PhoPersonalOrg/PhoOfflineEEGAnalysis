"""Catalog ddagrab desktop MKVs -> PhoPyMNEHelper screen graph -> day parquet store."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Union

import pandas as pd

from phoofflineeeganalysis.behavior_video.intervals import empty_intervals_df, empty_timeseries_df
from phoofflineeeganalysis.behavior_video.timeutils import parse_day
from phoofflineeeganalysis.offline_data_manager.screen_recording_analysis import is_ddagrab_desktop_filename, run_screen_analyses, screen_videos_df_from_catalog
from phoofflineeeganalysis.screen_recording.convert import concat_day_tables, convert_graph_results, empty_events_df
from phoofflineeeganalysis.screen_recording.recipe import normalize_screen_recipe
from phoofflineeeganalysis.screen_recording.store import ScreenStore

logger = logging.getLogger(__name__)

ProgressFn = Callable[..., None]
SCREEN_DETECTOR_IDS: Sequence[str] = ("screen_frame_features", "screen_idle", "screen_scene_changes", "screen_activity_rate", "screen_frustration_score")


class ScreenCancelled(Exception):
    pass


@dataclass
class DayScreenResult:
    day: str
    status: str
    intervals: pd.DataFrame = field(default_factory=empty_intervals_df)
    timeseries: pd.DataFrame = field(default_factory=empty_timeseries_df)
    events: pd.DataFrame = field(default_factory=empty_events_df)
    n_videos: int = 0
    n_events: int = 0
    day_dir: Optional[Path] = None
    summary: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None


def _noop_progress(message: str, **kwargs: Any) -> None:
    logger.info(message)


def _paths_from_records(records: Sequence[Any]) -> List[Path]:
    paths: List[Path] = []
    for rec in records:
        if isinstance(rec, (str, Path)):
            paths.append(Path(rec))
            continue
        if isinstance(rec, Mapping):
            raw = rec.get("video_path") or rec.get("path")
            if raw:
                paths.append(Path(str(raw)))
    ## END for rec in records...

    return paths


class ScreenRecordingPipeline:
    def __init__(self, recipe: Optional[Mapping[str, Any]] = None, store: Optional[ScreenStore] = None, catalog: Any = None):
        self.recipe = normalize_screen_recipe(recipe)
        self.store = store if store is not None else ScreenStore(self.recipe.get("output_root"))
        self.catalog = catalog


    @classmethod
    def from_app_paths(cls, paths: Any = None, **recipe_overrides: Any) -> "ScreenRecordingPipeline":
        from phoofflineeeganalysis.offline_data_manager.app_paths import AppPaths
        from phoofflineeeganalysis.offline_data_manager.media_catalog import MediaCatalog
        from phoofflineeeganalysis.screen_recording.recipe import recipe_from_process_defaults

        app_paths = paths if paths is not None else AppPaths.load()
        recipe = recipe_from_process_defaults(getattr(app_paths, "process_defaults", None), **recipe_overrides)
        catalog = MediaCatalog(app_paths.media_catalog_path) if hasattr(app_paths, "media_catalog_path") else None
        return cls(recipe=recipe, catalog=catalog)


    def _check_cancel(self, cancel_event: Optional[threading.Event]) -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise ScreenCancelled("screen-recording analysis cancelled")


    def catalog_video_rows(self, days: Optional[Sequence[Any]] = None) -> pd.DataFrame:
        if self.catalog is None:
            return pd.DataFrame()
        return screen_videos_df_from_catalog(self.catalog, days=days)


    def run_paths(self, paths: Sequence[Union[str, Path]], *, progress: Optional[ProgressFn] = None, cancel_event: Optional[threading.Event] = None, force: bool = False) -> Dict[str, DayScreenResult]:
        progress = progress or _noop_progress
        wanted = {str(Path(p).resolve()) for p in paths if is_ddagrab_desktop_filename(p)}
        rows = self.catalog_video_rows()
        if rows.empty:
            return {}
        rows = rows.loc[rows["video_file_path"].map(lambda p: str(Path(str(p)).resolve())).isin(wanted)]
        days = sorted({d.isoformat() if hasattr(d, "isoformat") else str(d) for d in rows["local_day"].tolist()})
        return self.run_days(days, progress=progress, cancel_event=cancel_event, force=force)


    def run_days(self, days: Sequence[Any], *, progress: Optional[ProgressFn] = None, cancel_event: Optional[threading.Event] = None, force: bool = False) -> Dict[str, DayScreenResult]:
        """Run the screen graph for local calendar *days* of cataloged ddagrab desktop MKVs."""
        progress = progress or _noop_progress
        wanted = [parse_day(d).isoformat() for d in days]
        results: Dict[str, DayScreenResult] = {}
        if self.catalog is None:
            raise ValueError("ScreenRecordingPipeline requires a media catalog")
        cache_dir = self.recipe.get("cache_dir")
        if cache_dir is None and hasattr(self.catalog, "db_path"):
            cache_dir = Path(self.catalog.db_path).parent / "screen_recording_cache"
        for day in wanted:
            self._check_cancel(cancel_event)
            if (not force) and self.store.has_day(day):
                intervals, timeseries, events, manifest = self.store.load_day(day)
                results[day] = DayScreenResult(day=day, status="cached", intervals=intervals, timeseries=timeseries, events=events, n_videos=int(manifest.get("n_videos") or 0), n_events=int(len(events)), day_dir=self.store.day_dir(day), summary=dict(manifest))
                progress(f"screen {day}: cached")
                continue
            results[day] = self._compute_day(day, cache_dir=cache_dir, progress=progress, cancel_event=cancel_event, force=force)
        ## END for day in wanted...

        return {day: results[day] for day in wanted}


    def _compute_day(self, day: str, *, cache_dir: Optional[Union[str, Path]], progress: ProgressFn, cancel_event: Optional[threading.Event], force: bool) -> DayScreenResult:
        self._check_cancel(cancel_event)
        rows = self.catalog_video_rows(days=[day])
        if rows.empty:
            summary = {"n_videos": 0, "n_intervals": 0, "n_events": 0, "monitors": []}
            day_dir = self.store.write_day(day, empty_intervals_df(), empty_timeseries_df(), empty_events_df(), summary)
            if hasattr(self.catalog, "upsert_screen_day"):
                self.catalog.upsert_screen_day(day=day, status="empty", n_videos=0, n_intervals=0, summary_json=json.dumps(summary), detectors_json=json.dumps(list(SCREEN_DETECTOR_IDS)), day_dir=day_dir)
            progress(f"screen {day}: no desktop videos")
            return DayScreenResult(day=day, status="empty", n_videos=0, n_events=0, day_dir=day_dir, summary=summary)

        progress(f"screen {day}: decoding {len(rows)} desktop video(s)")
        graph_by_group = run_screen_analyses(self.catalog, days=[day], cache_dir=cache_dir, use_cache=not bool(force))
        converted_parts = []
        monitors = []
        errors: List[str] = []
        idle_summaries: List[Dict[str, Any]] = []
        for (a_day, a_monitor), results in sorted(graph_by_group.items(), key=lambda kv: (str(kv[0][0]), int(kv[0][1]))):
            self._check_cancel(cancel_event)
            if str(a_day) != day and getattr(a_day, "isoformat", lambda: str(a_day))() != day:
                continue
            monitors.append(int(a_monitor))
            if not isinstance(results, dict) or not results:
                errors.append(f"monitor {a_monitor}: empty graph output")
                continue
            converted_parts.append(convert_graph_results(results, monitor=int(a_monitor)))
            idle = results.get("screen_idle") or {}
            if isinstance(idle, Mapping) and idle.get("summary"):
                idle_summaries.append({"monitor": int(a_monitor), **dict(idle.get("summary") or {})})
        ## END for (a_day, a_monitor), results in graph_by_group.items()...

        tables = concat_day_tables(converted_parts)
        source_paths = [str(Path(p).resolve()) for p in rows["video_file_path"].tolist()]
        summary = {"n_videos": int(len(rows)), "n_intervals": int(len(tables["intervals"])), "n_events": int(len(tables["events"])), "monitors": monitors, "idle": idle_summaries, "errors": errors, "source_paths": source_paths, "detectors": list(SCREEN_DETECTOR_IDS)}
        day_dir = self.store.write_day(day, tables["intervals"], tables["timeseries"], tables["events"], summary)
        status = "partial" if errors else "computed"
        if hasattr(self.catalog, "upsert_screen_day"):
            self.catalog.upsert_screen_day(day=day, status=status, n_videos=int(len(rows)), n_intervals=int(len(tables["intervals"])), summary_json=json.dumps(summary, default=str), detectors_json=json.dumps(list(SCREEN_DETECTOR_IDS)), day_dir=day_dir, error="; ".join(errors) or None)
        if hasattr(self.catalog, "upsert_screen_result"):
            for src in source_paths:
                self.catalog.upsert_screen_result(video_path=src, status=status, n_events=int(len(tables["events"])))
            ## END for src in source_paths...
        progress(f"screen {day}: {status} ({len(tables['intervals'])} intervals)")
        return DayScreenResult(day=day, status=status, intervals=tables["intervals"], timeseries=tables["timeseries"], events=tables["events"], n_videos=int(len(rows)), n_events=int(len(tables["events"])), day_dir=day_dir, summary=summary, error="; ".join(errors) or None)


def days_between(since: Any, until: Any) -> List[date]:
    start = parse_day(since)
    end = parse_day(until)
    if end < start:
        start, end = end, start
    out: List[date] = []
    cur = start
    while cur <= end:
        out.append(cur)
        cur = cur + timedelta(days=1)
    return out


__all__ = ["SCREEN_DETECTOR_IDS", "DayScreenResult", "ScreenCancelled", "ScreenRecordingPipeline", "days_between", "_paths_from_records"]
