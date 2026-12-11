"""Behavior video pipeline: catalog rows -> cached per-video features -> per-day stitched detections.

Usage:
    from phoofflineeeganalysis.behavior_video.pipeline import BehaviorVideoPipeline

    pipe = BehaviorVideoPipeline.from_app_paths()
    result = pipe.run_days(["2026-12-07"])               # extract missing features, then detect
    intervals, timeseries, manifest = pipe.store.load_day("2026-12-07")
"""

from __future__ import annotations

import json
import logging
import threading
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Union

import numpy as np
import pandas as pd

from phoofflineeeganalysis.behavior_video.aggregate import clip_intervals, stitch_features, summarize_day
from phoofflineeeganalysis.behavior_video.detectors import DetectorOutput, get_detector, order_detectors
from phoofflineeeganalysis.behavior_video.extractors import get_extractor
from phoofflineeeganalysis.behavior_video.frame_source import FrameSource
from phoofflineeeganalysis.behavior_video.intervals import coverage_mask_intervals, empty_intervals_df, empty_timeseries_df
from phoofflineeeganalysis.behavior_video.recipe import effective_extractor_ids, load_plugin_modules, normalize_behavior_recipe, recipe_from_process_defaults
from phoofflineeeganalysis.behavior_video.store import BehaviorStore, video_feature_key
from phoofflineeeganalysis.behavior_video.timeutils import local_day_bounds_unix, local_days_spanned, parse_day, to_unix

logger = logging.getLogger(__name__)

ProgressFn = Callable[..., None]


class BehaviorCancelled(Exception):
    pass


@dataclass
class VideoJob:
    video_path: Path
    start_unix: float
    end_unix: float
    duration_s: Optional[float]
    fps: Optional[float]
    file_size: Optional[int]
    mtime: Optional[float]


@dataclass
class VideoFeatureResult:
    video_path: str
    status: str
    feature_key: str = ""
    feature_dir: Optional[Path] = None
    n_frames: int = 0
    computed_extractors: List[str] = field(default_factory=list)
    cached_extractors: List[str] = field(default_factory=list)
    error: Optional[str] = None


@dataclass
class DayBehaviorResult:
    day: str
    status: str
    intervals: pd.DataFrame = field(default_factory=empty_intervals_df)
    timeseries: pd.DataFrame = field(default_factory=empty_timeseries_df)
    summary: Dict[str, Any] = field(default_factory=dict)
    n_videos: int = 0
    day_dir: Optional[Path] = None
    detector_errors: Dict[str, str] = field(default_factory=dict)
    error: Optional[str] = None


def _noop_progress(message: str, **kwargs: Any) -> None:
    logger.info(message)


def _as_float(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if np.isfinite(f) else None


class BehaviorVideoPipeline:
    def __init__(self, recipe: Optional[Mapping[str, Any]] = None, store: Optional[BehaviorStore] = None, catalog: Any = None):
        self.recipe = normalize_behavior_recipe(recipe)
        load_plugin_modules(self.recipe)
        self.store = store if store is not None else BehaviorStore(self.recipe.get("output_root"))
        self.catalog = catalog


    @classmethod
    def from_app_paths(cls, paths: Any = None, **recipe_overrides: Any) -> "BehaviorVideoPipeline":
        from phoofflineeeganalysis.offline_data_manager.app_paths import AppPaths
        from phoofflineeeganalysis.offline_data_manager.media_catalog import MediaCatalog

        paths = paths if paths is not None else AppPaths.load()
        recipe = recipe_from_process_defaults(paths.process_defaults, **recipe_overrides)
        return cls(recipe=recipe, catalog=MediaCatalog(paths.media_catalog_path))


    # ------------------------------------------------------------------ catalog rows

    def job_from_row(self, row: Union[Mapping[str, Any], pd.Series]) -> Optional[VideoJob]:
        """Catalog row (``video_path``, ``start_datetime``, ``duration_sec``/``end_datetime``, ``fps``, ``file_size``, ``mtime``) -> job."""
        r = dict(row)
        path = r.get("video_path") or r.get("path")
        if not path:
            return None
        naive_tz = self.recipe.get("naive_datetime_tz")
        start = to_unix(r.get("start_datetime"), naive_tz=naive_tz)
        if start is None:
            return None
        duration = _as_float(r.get("duration_sec"))
        end = to_unix(r.get("end_datetime"), naive_tz=naive_tz)
        if end is None:
            end = start + (duration or 0.0)
        size = r.get("file_size")
        return VideoJob(video_path=Path(str(path)), start_unix=float(start), end_unix=float(end), duration_s=duration, fps=_as_float(r.get("fps")), file_size=int(size) if _as_float(size) is not None else None, mtime=_as_float(r.get("mtime")))


    def catalog_video_rows(self, start_unix: Optional[float] = None, end_unix: Optional[float] = None) -> pd.DataFrame:
        """Canonical webcam (``recipe['categories']``) rows overlapping ``[start_unix, end_unix)``."""
        if self.catalog is None:
            raise RuntimeError("BehaviorVideoPipeline has no catalog; pass rows explicitly or use from_app_paths()")
        try:
            df = self.catalog.load_videos_df(parse_datetimes=False)
        except TypeError:
            df = self.catalog.load_videos_df()
        if df.empty:
            return df
        df = df.loc[df["category"].astype(str).isin(set(self.recipe["categories"]))]
        if "media_kind" in df.columns:
            df = df.loc[df["media_kind"].astype(str) == "video"]
        if not self.recipe.get("include_duplicates") and "is_duplicate" in df.columns:
            df = df.loc[~df["is_duplicate"].astype(bool)]
        if df.empty or (start_unix is None and end_unix is None):
            return df.reset_index(drop=True)
        jobs = [self.job_from_row(r) for _, r in df.iterrows()]
        keep = []
        for job in jobs:
            ok = job is not None
            if ok and start_unix is not None:
                ok = job.end_unix > float(start_unix)
            if ok and end_unix is not None:
                ok = job.start_unix < float(end_unix)
            keep.append(ok)
        ## END for job in jobs...

        return df.loc[keep].reset_index(drop=True)


    def catalog_rows_for_day(self, day: Any) -> pd.DataFrame:
        start, end = local_day_bounds_unix(day, self.recipe["timezone"])
        return self.catalog_video_rows(start, end)


    # ------------------------------------------------------------------ features

    def _extractor_plan(self) -> List[str]:
        return effective_extractor_ids(self.recipe)


    def extractor_params(self, ext: Any) -> Dict[str, Any]:
        """Merged params; recipe ``device`` applies unless the extractor's params set one explicitly."""
        explicit = dict((self.recipe.get("params_by_extractor") or {}).get(ext.id) or {})
        params = ext.merge_params(explicit)
        if "device" in params and "device" not in explicit and self.recipe.get("device"):
            params["device"] = self.recipe["device"]
        return params


    def feature_dir_for(self, job: VideoJob) -> tuple:
        key = video_feature_key(job.video_path, job.file_size, job.mtime, float(self.recipe["sample_fps"]), self.recipe.get("resize_max"), self.recipe.get("max_duration_s"))
        return key, self.store.video_dir(job.video_path, key)


    def missing_extractors(self, job: VideoJob) -> List[str]:
        _key, vdir = self.feature_dir_for(job)
        cached = self.store.cached_extractors(vdir)
        missing = []
        for eid in self._extractor_plan():
            ext = get_extractor(eid)
            if cached.get(eid) != ext.params_digest(self.extractor_params(ext)):
                missing.append(eid)
        ## END for eid in self._extractor_plan()...

        return missing


    def ensure_video_features(self, job: VideoJob, *, force: bool = False, progress: Optional[ProgressFn] = None, cancel_event: Optional[threading.Event] = None) -> VideoFeatureResult:
        """Run (only) the extractors whose cached output is missing or stale, reading the video once."""
        progress = progress or _noop_progress
        key, vdir = self.feature_dir_for(job)
        plan = self._extractor_plan()
        params_by = self.recipe.get("params_by_extractor") or {}
        todo = list(plan) if force else self.missing_extractors(job)
        cached_ok = [e for e in plan if e not in todo]
        if not todo:
            return VideoFeatureResult(video_path=str(job.video_path), status="computed", feature_key=key, feature_dir=vdir, cached_extractors=cached_ok)
        unavailable = [e for e in todo if not get_extractor(e).is_available()]
        if unavailable:
            logger.warning("Skipping unavailable extractors (missing backends): %s", unavailable)
        run_ids = [e for e in plan if e in todo and e not in unavailable]
        for eid in list(run_ids):
            for dep in get_extractor(eid).effective_requires(get_extractor(eid).merge_params(params_by.get(eid))):
                if dep not in run_ids and dep not in unavailable:
                    run_ids.append(dep)
            ## END for dep in ...

        ## END for eid in list(run_ids)...

        run_ids = [e for e in plan if e in run_ids]
        if not run_ids:
            return VideoFeatureResult(video_path=str(job.video_path), status="partial" if cached_ok else "failed", feature_key=key, feature_dir=vdir, cached_extractors=cached_ok, error=f"unavailable extractors: {unavailable}")
        if not job.video_path.exists():
            return VideoFeatureResult(video_path=str(job.video_path), status="failed", feature_key=key, feature_dir=vdir, error="video file not found")
        exts = [get_extractor(e) for e in run_ids]
        params = {e.id: self.extractor_params(e) for e in exts}
        src = FrameSource(job.video_path, start_unix=job.start_unix, sample_fps=float(self.recipe["sample_fps"]), resize_max=self.recipe.get("resize_max"), duration_hint_s=job.duration_s, fps_hint=job.fps, max_duration_s=self.recipe.get("max_duration_s"))
        info = src.open()
        expected = src.expected_num_samples()
        for ext in exts:
            ext.begin(info, params[ext.id])
        ## END for ext in exts...

        base_cols: Dict[str, List[Any]] = {"frame_idx": [], "t_rel_s": [], "t_unix": []}
        rows: Dict[str, List[Dict[str, Any]]] = {e.id: [] for e in exts}
        n = 0
        try:
            for batch in src.iter_batches(int(self.recipe.get("batch_size", 32))):
                if cancel_event is not None and cancel_event.is_set():
                    raise BehaviorCancelled(str(job.video_path))
                base_cols["frame_idx"].extend(batch.frame_idx.tolist())
                base_cols["t_rel_s"].extend(batch.t_rel_s.tolist())
                base_cols["t_unix"].extend(batch.t_unix.tolist())
                for ext in exts:
                    rows[ext.id].extend(ext.process_batch(batch, params[ext.id]))
                ## END for ext in exts...

                n += len(batch)
                if n % (int(self.recipe.get("batch_size", 32)) * 25) < len(batch):
                    progress(f"Behavior features {job.video_path.name}: {n}/{expected or '?'} frames", current=n, total=expected or None)
            ## END for batch in src.iter_batches(...)...

        finally:
            for ext in exts:
                try:
                    ext.end()
                except Exception:
                    logger.exception("extractor %s end() failed", ext.id)
            ## END for ext in exts...

        base = pd.DataFrame(base_cols)
        video_meta = {"video_path": str(job.video_path), "feature_key": key, "start_unix": job.start_unix, "end_unix": job.end_unix, "fps": info.fps, "n_frames": info.n_frames, "width": info.width, "height": info.height, "resized_width": info.resized_width, "resized_height": info.resized_height, "norm_scale": info.norm_scale, "time_scale": info.time_scale, "sample_fps": info.sample_fps, "file_size": job.file_size, "mtime": job.mtime}
        for ext in exts:
            df = pd.concat([base, pd.DataFrame(rows[ext.id], index=base.index)], axis=1) if rows[ext.id] else base.copy()
            self.store.write_extractor_features(vdir, ext.id, df, version=ext.version, params_digest=ext.params_digest(params[ext.id]), params=params[ext.id], video_meta=video_meta)
        ## END for ext in exts...

        status = "partial" if unavailable else "computed"
        return VideoFeatureResult(video_path=str(job.video_path), status=status, feature_key=key, feature_dir=vdir, n_frames=n, computed_extractors=[e.id for e in exts], cached_extractors=cached_ok, error=f"unavailable extractors: {unavailable}" if unavailable else None)


    def load_job_features(self, job: VideoJob) -> Optional[pd.DataFrame]:
        _key, vdir = self.feature_dir_for(job)
        return self.store.load_video_features(vdir, self._extractor_plan())


    def _record_video_result(self, res: VideoFeatureResult) -> None:
        if self.catalog is None or not hasattr(self.catalog, "upsert_behavior_result"):
            return
        exts = {"computed": res.computed_extractors, "cached": res.cached_extractors}
        self.catalog.upsert_behavior_result(video_path=res.video_path, status=res.status, feature_key=res.feature_key, extractors_json=json.dumps(exts), n_frames=res.n_frames or None, feature_dir=res.feature_dir, error=res.error)


    # ------------------------------------------------------------------ detection

    def run_detectors(self, features: pd.DataFrame) -> tuple:
        """Run enabled detectors (dependency-ordered) on a stitched feature table."""
        params_by = self.recipe.get("params_by_detector") or {}
        outputs: Dict[str, DetectorOutput] = {}
        errors: Dict[str, str] = {}
        meta: Dict[str, Any] = {}
        for did in order_detectors(self.recipe.get("enabled_detectors") or []):
            det = get_detector(did)
            params = det.merge_params(params_by.get(did))
            meta[did] = {"version": det.version, "params_digest": det.params_digest(params), "params": params}
            missing_deps = [d for d in det.requires_detectors if d not in outputs]
            if missing_deps:
                errors[did] = f"skipped: upstream detectors failed {missing_deps}"
                continue
            if not det.can_run(features):
                errors[did] = f"skipped: missing extractors {list(det.requires_extractors)}"
                continue
            try:
                outputs[did] = det.detect(features, params, outputs)
            except Exception:
                errors[did] = traceback.format_exc()
                logger.exception("detector %s failed", did)
        ## END for did in order_detectors(...)...

        return outputs, errors, meta


    def detect_day(self, day: Any, rows: Optional[pd.DataFrame] = None, *, compute_missing: bool = True, force: bool = False, progress: Optional[ProgressFn] = None, cancel_event: Optional[threading.Event] = None, write: bool = True) -> DayBehaviorResult:
        progress = progress or _noop_progress
        d = parse_day(day)
        day_str = d.isoformat()
        start, end = local_day_bounds_unix(d, self.recipe["timezone"])
        rows = rows if rows is not None else self.catalog_rows_for_day(d)
        jobs = [j for j in (self.job_from_row(r) for _, r in rows.iterrows()) if j is not None] if rows is not None and not rows.empty else []
        jobs = [j for j in jobs if j.end_unix > start and j.start_unix < end]
        parts = []
        for i, job in enumerate(sorted(jobs, key=lambda j: j.start_unix)):
            if cancel_event is not None and cancel_event.is_set():
                raise BehaviorCancelled(day_str)
            if compute_missing:
                progress(f"[{day_str}] video {i + 1}/{len(jobs)}: {job.video_path.name}", current=i, total=len(jobs))
                try:
                    res = self.ensure_video_features(job, force=force, progress=progress, cancel_event=cancel_event)
                except BehaviorCancelled:
                    raise
                except Exception as exc:
                    res = VideoFeatureResult(video_path=str(job.video_path), status="failed", error=f"{type(exc).__name__}: {exc}")
                    logger.exception("feature extraction failed for %s", job.video_path)
                self._record_video_result(res)
            feats = self.load_job_features(job)
            if feats is not None and not feats.empty:
                parts.append((str(job.video_path), feats))
        ## END for i, job in enumerate(sorted(jobs, key=lambda j: j.start_unix))...

        features = stitch_features(parts, start, end)
        if features.empty:
            result = DayBehaviorResult(day=day_str, status="empty", n_videos=len(jobs), summary=summarize_day(None, None))
            if write and self.catalog is not None and hasattr(self.catalog, "upsert_behavior_day"):
                self.catalog.upsert_behavior_day(day=day_str, status="empty", n_videos=len(jobs), n_intervals=0, summary_json=json.dumps(result.summary))
            return result
        progress(f"[{day_str}] running detectors on {len(features)} samples from {len(parts)} videos")
        outputs, errors, det_meta = self.run_detectors(features)
        intervals = pd.concat([o.intervals for o in outputs.values() if o.intervals is not None and not o.intervals.empty] or [empty_intervals_df()], ignore_index=True)
        intervals = clip_intervals(intervals, start, end).sort_values(["start_unix", "detector_id"], kind="stable").reset_index(drop=True) if not intervals.empty else empty_intervals_df()
        timeseries = pd.concat([o.timeseries for o in outputs.values() if o.timeseries is not None and not o.timeseries.empty] or [empty_timeseries_df()], ignore_index=True)
        t = features["t_unix"].to_numpy(dtype=float)
        coverage = sum(e - s for s, e, _, _ in coverage_mask_intervals(t, float(self.recipe.get("max_gap_s", 5.0))))
        summary = summarize_day(intervals, timeseries, n_samples=len(features), coverage_s=coverage)
        status = "partial" if errors else "computed"
        result = DayBehaviorResult(day=day_str, status=status, intervals=intervals, timeseries=timeseries, summary=summary, n_videos=len(parts), detector_errors=errors)
        if write:
            manifest = {"day": day_str, "timezone": self.recipe["timezone"], "start_unix": start, "end_unix": end, "videos": [p for p, _ in parts], "detectors": det_meta, "detector_errors": errors, "summary": summary, "sample_fps": self.recipe["sample_fps"]}
            result.day_dir = self.store.write_day(d, intervals, timeseries, manifest)
            if self.catalog is not None and hasattr(self.catalog, "upsert_behavior_day"):
                self.catalog.upsert_behavior_day(day=day_str, status=status, n_videos=len(parts), n_intervals=len(intervals), summary_json=json.dumps(summary, default=str), detectors_json=json.dumps({k: {"version": v["version"], "params_digest": v["params_digest"]} for k, v in det_meta.items()}), day_dir=result.day_dir, error=json.dumps(errors) if errors else None)
        return result


    # ------------------------------------------------------------------ batch entry points

    def run_days(self, days: Sequence[Any], *, force: bool = False, detectors_only: bool = False, progress: Optional[ProgressFn] = None, cancel_event: Optional[threading.Event] = None) -> Dict[str, Any]:
        progress = progress or _noop_progress
        results: Dict[str, DayBehaviorResult] = {}
        for i, day in enumerate(days):
            progress(f"Behavior day {i + 1}/{len(days)}: {parse_day(day).isoformat()}", current=i, total=len(days))
            res = self.detect_day(day, compute_missing=not detectors_only, force=force, progress=progress, cancel_event=cancel_event)
            results[res.day] = res
        ## END for i, day in enumerate(days)...

        return {"days": results, "n_days": len(results), "n_intervals": int(sum(len(r.intervals) for r in results.values()))}


    def run_videos(self, rows: Union[pd.DataFrame, Sequence[Mapping[str, Any]]], *, force: bool = False, detectors_only: bool = False, progress: Optional[ProgressFn] = None, cancel_event: Optional[threading.Event] = None) -> Dict[str, Any]:
        """Extract features for the given videos, then re-run detection for every local day they touch."""
        progress = progress or _noop_progress
        rows_df = rows if isinstance(rows, pd.DataFrame) else pd.DataFrame(list(rows))
        jobs = [j for j in (self.job_from_row(r) for _, r in rows_df.iterrows()) if j is not None]
        video_results: List[VideoFeatureResult] = []
        if not detectors_only:
            for i, job in enumerate(jobs):
                if cancel_event is not None and cancel_event.is_set():
                    raise BehaviorCancelled(str(job.video_path))
                progress(f"Behavior features {i + 1}/{len(jobs)}: {job.video_path.name}", current=i, total=len(jobs))
                try:
                    res = self.ensure_video_features(job, force=force, progress=progress, cancel_event=cancel_event)
                except BehaviorCancelled:
                    raise
                except Exception as exc:
                    res = VideoFeatureResult(video_path=str(job.video_path), status="failed", error=f"{type(exc).__name__}: {exc}")
                    logger.exception("feature extraction failed for %s", job.video_path)
                self._record_video_result(res)
                video_results.append(res)
            ## END for i, job in enumerate(jobs)...

        days = sorted({d for j in jobs for d in local_days_spanned(j.start_unix, j.end_unix, self.recipe["timezone"])})
        day_results: Dict[str, DayBehaviorResult] = {}
        for day in days:
            day_rows = self.catalog_rows_for_day(day) if self.catalog is not None else rows_df
            res = self.detect_day(day, rows=day_rows, compute_missing=False, progress=progress, cancel_event=cancel_event)
            day_results[res.day] = res
        ## END for day in days...

        return {"videos": video_results, "days": day_results, "n_videos": len(jobs), "n_failed": sum(1 for r in video_results if r.status == "failed"), "n_intervals": int(sum(len(r.intervals) for r in day_results.values()))}


__all__ = ["BehaviorCancelled", "VideoJob", "VideoFeatureResult", "DayBehaviorResult", "BehaviorVideoPipeline"]
