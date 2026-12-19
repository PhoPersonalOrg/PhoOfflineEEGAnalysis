"""Catalog JSONL logs -> per-day interaction detectors -> parquet store."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Union

import pandas as pd

from phoofflineeeganalysis.behavior_video.intervals import empty_intervals_df, empty_timeseries_df
from phoofflineeeganalysis.behavior_video.timeutils import parse_day
from phoofflineeeganalysis.interaction_events.aggregate import load_day_events, stitch_focus_intervals, summarize_day
from phoofflineeeganalysis.interaction_events.detectors import get_detector, order_detectors
from phoofflineeeganalysis.interaction_events.recipe import load_plugin_modules, normalize_interaction_recipe
from phoofflineeeganalysis.interaction_events.store import InteractionStore

logger = logging.getLogger(__name__)

ProgressFn = Callable[..., None]


class InteractionCancelled(Exception):
    pass


@dataclass
class DayInteractionResult:
    day: str
    status: str
    intervals: pd.DataFrame = field(default_factory=empty_intervals_df)
    timeseries: pd.DataFrame = field(default_factory=empty_timeseries_df)
    n_logs: int = 0
    n_events: int = 0
    day_dir: Optional[Path] = None
    summary: Dict[str, Any] = field(default_factory=dict)
    detector_errors: Dict[str, str] = field(default_factory=dict)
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
            raw = rec.get("video_path") or rec.get("source_path") or rec.get("path")
            if raw:
                paths.append(Path(str(raw)))
    ## END for rec in records...

    return paths


class InteractionEventsPipeline:
    def __init__(self, recipe: Optional[Mapping[str, Any]] = None, store: Optional[InteractionStore] = None, catalog: Any = None):
        self.recipe = normalize_interaction_recipe(recipe)
        load_plugin_modules(self.recipe)
        self.store = store if store is not None else InteractionStore(self.recipe.get("output_root"))
        self.catalog = catalog


    @classmethod
    def from_app_paths(cls, paths: Any = None, **recipe_overrides: Any) -> "InteractionEventsPipeline":
        from phoofflineeeganalysis.offline_data_manager.app_paths import AppPaths
        from phoofflineeeganalysis.offline_data_manager.media_catalog import MediaCatalog

        app_paths = paths if paths is not None else AppPaths.load()
        recipe = normalize_interaction_recipe(getattr(app_paths, "process_defaults", {}).get("interaction_recipe") if hasattr(app_paths, "process_defaults") else None, **recipe_overrides)
        catalog = MediaCatalog(app_paths.media_catalog_path) if hasattr(app_paths, "media_catalog_path") else None
        return cls(recipe=recipe, catalog=catalog)


    def _check_cancel(self, cancel_event: Optional[threading.Event]) -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise InteractionCancelled("interaction analysis cancelled")


    def run_paths(self, paths: Sequence[Union[str, Path]], *, progress: Optional[ProgressFn] = None, cancel_event: Optional[threading.Event] = None, force: bool = False) -> Dict[str, DayInteractionResult]:
        progress = progress or _noop_progress
        file_paths = [Path(p) for p in paths if Path(p).suffix.lower() == ".jsonl" and Path(p).is_file()]
        tz_name = str(self.recipe.get("timezone") or "America/Los_Angeles")
        by_day = load_day_events(file_paths, tz_name)
        results: Dict[str, DayInteractionResult] = {}
        for day, events in sorted(by_day.items()):
            self._check_cancel(cancel_event)
            if (not force) and self.store.has_day(day):
                intervals, timeseries, _events, manifest = self.store.load_day(day)
                results[day] = DayInteractionResult(day=day, status="cached", intervals=intervals, timeseries=timeseries, n_logs=int(manifest.get("n_logs") or 0), n_events=int(len(events)), day_dir=self.store.day_dir(day), summary=dict(manifest))
                progress(f"interaction {day}: cached")
                continue
            results[day] = self._detect_day(day, events, file_paths, progress=progress, cancel_event=cancel_event)
        ## END for day, events in sorted(by_day.items())...

        return results


    def run_days(self, days: Sequence[Any], *, progress: Optional[ProgressFn] = None, cancel_event: Optional[threading.Event] = None, force: bool = False) -> Dict[str, DayInteractionResult]:
        """Run detectors for local calendar *days* using catalog InteractionEvents rows (or an explicit path scan)."""
        progress = progress or _noop_progress
        wanted = {parse_day(d).isoformat() for d in days}
        paths = self._catalog_paths_for_days(wanted)
        results = self.run_paths(paths, progress=progress, cancel_event=cancel_event, force=force)
        for day in sorted(wanted):
            if day not in results:
                results[day] = DayInteractionResult(day=day, status="empty", n_logs=0, n_events=0, summary={"n_events": 0, "n_logs": 0, "n_intervals": 0})
                progress(f"interaction {day}: no logs")
        ## END for day in sorted(wanted)...

        return {day: results[day] for day in sorted(wanted)}


    def _catalog_paths_for_days(self, wanted_days: set) -> List[Path]:
        if self.catalog is None or not hasattr(self.catalog, "load_videos_df"):
            return []
        df = self.catalog.load_videos_df()
        if df is None or df.empty:
            return []
        cats = set(self.recipe.get("categories") or ["InteractionEvents"])
        if "category" in df.columns:
            df = df.loc[df["category"].astype(str).isin(cats)]
        if "media_kind" in df.columns:
            df = df.loc[df["media_kind"].astype(str) == "events"]
        paths: List[Path] = []
        tz_name = str(self.recipe.get("timezone") or "America/Los_Angeles")
        for row in df.itertuples(index=False):
            raw = getattr(row, "video_path", None)
            if not raw:
                continue
            start = getattr(row, "start_datetime", None)
            end = getattr(row, "end_datetime", None)
            touched = set()
            for value in (start, end):
                if value is None or (isinstance(value, float) and pd.isna(value)):
                    continue
                ts = pd.Timestamp(value)
                if ts.tzinfo is None:
                    ts = ts.tz_localize("UTC")
                touched.add(ts.tz_convert(tz_name).date().isoformat())
            ## END for value in (start, end)...

            if not touched or touched.intersection(wanted_days):
                paths.append(Path(str(raw)))
        ## END for row in df.itertuples(index=False)...

        return paths


    def _detect_day(self, day: str, events: pd.DataFrame, file_paths: Sequence[Path], *, progress: ProgressFn, cancel_event: Optional[threading.Event]) -> DayInteractionResult:
        self._check_cancel(cancel_event)
        detector_ids = order_detectors(self.recipe.get("enabled_detectors") or [])
        params_by = self.recipe.get("params_by_detector") or {}
        interval_parts = []
        series_parts = []
        errors: Dict[str, str] = {}
        upstream: Dict[str, Any] = {}
        for did in detector_ids:
            self._check_cancel(cancel_event)
            try:
                detector = get_detector(did)
                params = detector.merge_params(params_by.get(did))
                output = detector.detect(events, params, upstream)
                upstream[did] = output
                if output.intervals is not None and not output.intervals.empty:
                    interval_parts.append(output.intervals)
                if output.timeseries is not None and not output.timeseries.empty:
                    series_parts.append(output.timeseries)
            except Exception as exc:
                errors[did] = str(exc)
                logger.exception("interaction detector %s failed", did)
        ## END for did in detector_ids...

        intervals = pd.concat(interval_parts, ignore_index=True) if interval_parts else empty_intervals_df()
        timeseries = pd.concat(series_parts, ignore_index=True) if series_parts else empty_timeseries_df()
        intervals = stitch_focus_intervals(intervals, float(self.recipe.get("max_gap_s") or 2.0))
        if not intervals.empty and "start_unix" in intervals.columns:
            intervals = intervals.sort_values(["start_unix", "detector_id"], kind="stable").reset_index(drop=True)
        source_paths = sorted({str(p) for p in events["source_path"].dropna().unique()}) if "source_path" in events.columns else []
        used_logs = [p for p in file_paths if str(p) in set(source_paths) or str(p.resolve()) in set(source_paths)]
        summary = summarize_day(intervals, n_events=len(events), n_logs=len(source_paths))
        summary["detector_errors"] = errors
        manifest = {**summary, "detectors": detector_ids, "timezone": self.recipe.get("timezone"), "source_paths": source_paths}
        day_dir = self.store.write_day(day, intervals, timeseries, events, manifest)
        status = "partial" if errors else "computed"
        if self.catalog is not None and hasattr(self.catalog, "upsert_interaction_day"):
            self.catalog.upsert_interaction_day(day=day, status=status, n_logs=len(source_paths), n_intervals=int(len(intervals)), summary_json=json.dumps(summary, default=str), detectors_json=json.dumps(detector_ids), day_dir=day_dir, error="; ".join(f"{k}: {v}" for k, v in errors.items()) or None)
            if hasattr(self.catalog, "upsert_interaction_result"):
                counts = events["source_path"].value_counts() if "source_path" in events.columns else {}
                for src, n in (counts.items() if hasattr(counts, "items") else []):
                    self.catalog.upsert_interaction_result(source_path=str(src), status=status, n_events=int(n))
                ## END for src, n in counts.items()...
        progress(f"interaction {day}: {status} ({len(intervals)} intervals)")
        return DayInteractionResult(day=day, status=status, intervals=intervals, timeseries=timeseries, n_logs=len(used_logs) or len(source_paths), n_events=int(len(events)), day_dir=day_dir, summary=summary, detector_errors=errors)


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


__all__ = ["InteractionEventsPipeline", "InteractionCancelled", "DayInteractionResult", "days_between", "_paths_from_records"]
