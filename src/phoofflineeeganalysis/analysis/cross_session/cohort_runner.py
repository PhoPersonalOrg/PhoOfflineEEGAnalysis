"""Ensure session deps + run/cached cross-session analyses with co-located viz."""

from __future__ import annotations

import gc
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Union
from zoneinfo import ZoneInfo

import pandas as pd
from phopymnehelper.analysis.computations.protocol import SessionFingerprint

from phoofflineeeganalysis.analysis.cross_session.artifact_accessor import ArtifactAccessor
from phoofflineeeganalysis.analysis.cross_session.feature_store import SessionFeatureStore, is_filename_key, is_filename_key
from phoofflineeeganalysis.analysis.cross_session.metrics import enrich_metrics_with_local_time
from phoofflineeeganalysis.analysis.cross_session.protocol import DEFAULT_TIMEZONE, SESSION_SUMMARY_FEATURE_SET, CohortContext, CohortResult, CohortSpec, CrossSessionAnalysis, SessionRef
from phoofflineeeganalysis.analysis.cross_session.registry import ensure_default_analyses, get_analysis
from phoofflineeeganalysis.analysis.cross_session.result_cache import CohortResultCache, data_fingerprint, viz_fingerprint
from phoofflineeeganalysis.analysis.cross_session.selection import sessions_frame_with_local_dates
from phoofflineeeganalysis.analysis.cross_session.viz.interactive import save_panel_html
from phoofflineeeganalysis.offline_data_manager.app_paths import AppPaths
from phoofflineeeganalysis.offline_data_manager.computation_recipe import expected_cache_keys_for_session, recipe_from_process_defaults
from phoofflineeeganalysis.offline_data_manager.service import OfflineDataManagerService


class CohortRunner:
    """Orchestrates select → ensure → feature load → compute/cache → viz for one analysis."""

    def __init__(self, *, service: Optional[OfflineDataManagerService] = None, paths: Optional[AppPaths] = None, feature_store: Optional[SessionFeatureStore] = None, result_cache: Optional[CohortResultCache] = None, outputs_root: Optional[Union[str, Path]] = None, cache_root: Optional[Union[str, Path]] = None):
        self.service = service if service is not None else OfflineDataManagerService(paths=paths)
        self.paths = self.service.paths
        self.feature_store = feature_store if feature_store is not None else SessionFeatureStore(paths=self.paths)
        out_root = Path(outputs_root) if outputs_root is not None else Path("C:/AITEMP/PhoOfflineEEGAnalysisOutputs")
        self.outputs_root = out_root
        cache_dir = Path(cache_root) if cache_root is not None else out_root / "cross_session_cache"
        self.result_cache = result_cache if result_cache is not None else CohortResultCache(cache_dir)
        self.artifacts = ArtifactAccessor(outputs_root=out_root, paths=self.paths)


    @property
    def catalog(self):
        return self.service.session_catalog


    @property
    def recipe(self) -> Dict[str, Any]:
        return recipe_from_process_defaults(self.paths.process_defaults)


    def _resolve_analysis(self, analysis: Union[str, CrossSessionAnalysis]) -> CrossSessionAnalysis:
        ensure_default_analyses()
        if isinstance(analysis, CrossSessionAnalysis):
            return analysis
        return get_analysis(str(analysis))


    def _spec_from_params(self, analysis: CrossSessionAnalysis, params: Mapping[str, Any], spec: Optional[CohortSpec]) -> CohortSpec:
        if spec is not None:
            return spec
        tz_name = str(params.get("timezone", analysis.default_params.get("timezone", DEFAULT_TIMEZONE)))
        days = params.get("days")
        end_local = params.get("end_local")
        start_local = params.get("start_local")
        if days is not None and end_local is None and start_local is None:
            end_local = datetime.now(ZoneInfo(tz_name)).date()
            start_local = end_local - timedelta(days=int(days))
        weekdays = params.get("weekdays")
        if weekdays is not None:
            weekdays = tuple(int(w) for w in weekdays)
        xdf_paths = params.get("xdf_paths")
        if xdf_paths is not None:
            xdf_paths = tuple(Path(p) for p in xdf_paths)
        return CohortSpec(start_local=start_local, end_local=end_local, weekdays=weekdays, timezone_name=tz_name, xdf_paths=xdf_paths)


    def partition_coverage(self, paths: Sequence[Path], goals: Sequence[str]) -> Dict[str, List[Path]]:
        """Partition sessions into present / missing / stale relative to *goals* under current recipe."""
        present: List[Path] = []
        missing: List[Path] = []
        stale: List[Path] = []
        goal_list = list(goals)
        if not goal_list:
            return {"present": list(paths), "missing": [], "stale": []}
        for path in paths:
            try:
                mtime = path.stat().st_mtime if path.is_file() else None
            except OSError:
                mtime = None
            fp = SessionFingerprint.from_path(path, mtime=mtime)
            expected = expected_cache_keys_for_session(fp, recipe=self.recipe, goals=goal_list)
            cov = self.catalog.computation_coverage(path, expected, required_goals=goal_list)
            if cov.get("complete"):
                present.append(path)
            elif cov.get("stale"):
                stale.append(path)
            else:
                missing.append(path)
        ## END for path in paths...

        return {"present": present, "missing": missing, "stale": stale}


    def ensure_session_goals(self, paths: Sequence[Path], goals: Sequence[str], *, chunk_size: int = 3, progress: Optional[Callable[..., None]] = None, skip_ensure: bool = False) -> Dict[str, Any]:
        if skip_ensure or not goals or not paths:
            return {"skipped": True, "n": 0, "need": []}
        parts = self.partition_coverage(paths, goals)
        need = list(parts["missing"]) + list(parts["stale"])
        if not need:
            return {"skipped": True, "n": 0, "need": [], "coverage": parts}
        for start in range(0, len(need), max(1, int(chunk_size))):
            chunk = need[start:start + chunk_size]
            if progress is not None:
                progress(f"Ensuring goals {list(goals)} for chunk {start // chunk_size + 1}: {[p.name for p in chunk]}")
            self.service.compute_sessions(chunk, progress=progress)
            gc.collect()
        ## END for start in range(0, len(need), max(1, int(chunk_size)))...

        return {"skipped": False, "n": len(need), "need": need, "coverage": parts}


    def _session_refs(self, paths: Sequence[Path], *, timezone_name: str, goals: Sequence[str]) -> List[SessionRef]:
        frame = sessions_frame_with_local_dates(self.catalog, timezone_name=timezone_name)
        by_path = {}
        if not frame.empty and "xdf_path" in frame.columns:
            for _, row in frame.iterrows():
                by_path[str(Path(row["xdf_path"]).resolve())] = row
            ## END for _, row in frame.iterrows()...

        refs: List[SessionRef] = []
        for path in paths:
            key = str(path.resolve())
            row = by_path.get(key)
            cache_keys: Dict[str, str] = {}
            try:
                mtime = path.stat().st_mtime if path.is_file() else None
            except OSError:
                mtime = None
            if goals:
                expected = expected_cache_keys_for_session(SessionFingerprint.from_path(path, mtime=mtime), recipe=self.recipe, goals=list(goals))
                cache_keys = {nid: str(meta.get("cache_key_hex") or "") for nid, meta in expected.items()}
            if row is not None:
                refs.append(SessionRef(xdf_path=path, xdf_filename=str(row.get("xdf_filename") or path.name), local_date=str(row.get("local_date") or ""), weekday=int(row["weekday"]) if pd.notna(row.get("weekday")) else -1, weekday_name=str(row.get("weekday_name") or ""), recording_datetime_utc=str(row.get("recording_datetime") or ""), cache_keys=cache_keys))
            else:
                refs.append(SessionRef(xdf_path=path, xdf_filename=path.name, local_date="", weekday=-1, weekday_name="", cache_keys=cache_keys))
        ## END for path in paths...

        return refs


    def summary_csvs(self) -> List[Path]:
        summaries_dir = self.outputs_root / "session_summaries"
        if not summaries_dir.is_dir():
            return []
        return sorted([p for p in summaries_dir.glob("*session_summaries.csv") if not p.name.endswith("_empty.csv") and not p.name.startswith("_")], key=lambda p: p.stat().st_mtime)


    def backfill_summaries(self, *, feature_set_id: str = SESSION_SUMMARY_FEATURE_SET, only_changed: bool = True) -> int:
        """Ingest new/changed ``session_summaries/*session_summaries.csv`` exports into the feature store."""
        return self.feature_store.backfill_from_summary_csvs(self.summary_csvs(), feature_set_id=feature_set_id, only_changed=only_changed)


    def _load_metrics(self, paths: Sequence[Path], feature_sets: Sequence[str], *, timezone_name: str, preferred_keys: Optional[Mapping[str, str]] = None, start_local=None, end_local=None) -> pd.DataFrame:
        primary = feature_sets[0] if feature_sets else SESSION_SUMMARY_FEATURE_SET
        # Summary CSVs are session_summary_v1 only. Backfilling them into another feature set would mix whole-head scalars into laterality rows.
        if primary == SESSION_SUMMARY_FEATURE_SET:
            self.backfill_summaries(feature_set_id=primary)
        df = self.feature_store.load_frame(feature_set_id=primary, xdf_paths=None, preferred_cache_keys=preferred_keys)
        if df.empty:
            return df
        # Path-keyed rows must match the cohort path; filename-keyed rows (CSV backfill) can only match by filename.
        if paths:
            path_names = {p.name for p in paths}
            resolved = {str(p.resolve()) for p in paths}
            store_paths = df["_xdf_path"].astype(str)
            names = df["xdf_filename"].astype(str) if "xdf_filename" in df.columns else store_paths.map(lambda s: Path(s).name)
            by_filename = store_paths.map(is_filename_key)
            df = df.loc[(by_filename & names.isin(path_names)) | (~by_filename & store_paths.isin(resolved))].copy()
            # The same session can exist both path-keyed (new computes) and filename-keyed (CSV backfill); keep the path-keyed row.
            if "xdf_filename" in df.columns and "meas_date" in df.columns and not df.empty:
                df["_is_filename_key"] = df["_xdf_path"].map(is_filename_key)
                df = df.sort_values("_is_filename_key", ascending=False, kind="stable").drop_duplicates(subset=["xdf_filename", "meas_date"], keep="last").drop(columns=["_is_filename_key"])
        try:
            df = enrich_metrics_with_local_time(df, timezone_name=timezone_name)
        except Exception:
            pass
        if start_local is not None or end_local is not None:
            if "local_date" in df.columns:
                if start_local is not None:
                    df = df.loc[df["local_date"] >= start_local.strftime("%Y-%m-%d")]
                if end_local is not None:
                    df = df.loc[df["local_date"] <= end_local.strftime("%Y-%m-%d")]
        return df.reset_index(drop=True)


    def ensure_and_run(self, analysis: Union[str, CrossSessionAnalysis], *, spec: Optional[CohortSpec] = None, params: Optional[Mapping[str, Any]] = None, output_dir: Optional[Union[str, Path]] = None, export_pngs: bool = True, export_html: bool = True, refresh_viz: bool = False, skip_ensure: bool = False, chunk_size: int = 3, progress: Optional[Callable[..., None]] = None) -> Dict[str, Any]:
        analysis_obj = self._resolve_analysis(analysis)
        merged_params = analysis_obj.merge_params(params)
        cohort_spec = self._spec_from_params(analysis_obj, merged_params, spec)
        paths = analysis_obj.select(self.catalog, cohort_spec, merged_params)
        goals = tuple(analysis_obj.requires_session_goals or ())
        ensure_info = self.ensure_session_goals(paths, goals, chunk_size=chunk_size, progress=progress, skip_ensure=skip_ensure)

        refs = self._session_refs(paths, timezone_name=cohort_spec.timezone_name, goals=goals)
        # Fingerprint uses sorted per-session dep keys (or path strings when no goals)
        session_key_material: List[str] = []
        preferred: Dict[str, str] = {}
        for ref in refs:
            if ref.cache_keys:
                joined = ",".join(f"{k}:{v}" for k, v in sorted(ref.cache_keys.items()))
                session_key_material.append(f"{ref.xdf_path.resolve()}|{joined}")
                # Prefer a stable primary goal key when present
                primary_goal = goals[0] if goals else None
                if primary_goal and primary_goal in ref.cache_keys:
                    preferred[str(ref.xdf_path.resolve())] = ref.cache_keys[primary_goal]
            else:
                session_key_material.append(str(ref.xdf_path.resolve()))
        ## END for ref in refs...

        # Actual inputs feed the fingerprint so newly computed sessions invalidate the cached cohort result.
        metrics = pd.DataFrame()
        if analysis_obj.requires_feature_sets:
            metrics = self._load_metrics(paths, analysis_obj.requires_feature_sets, timezone_name=cohort_spec.timezone_name, preferred_keys=preferred, start_local=cohort_spec.start_local, end_local=cohort_spec.end_local)
            if not metrics.empty:
                session_key_material.extend(sorted(f"feat|{p}|{k}|{c}" for p, k, c in zip(metrics["_xdf_path"], metrics["_cache_key_hex"], metrics["_computed_at"])))
        if "spectrogram_npz" in (analysis_obj.requires_artifacts or ()):
            lo = cohort_spec.start_local.strftime("%Y-%m-%d") if cohort_spec.start_local is not None else ""
            hi = cohort_spec.end_local.strftime("%Y-%m-%d") if cohort_spec.end_local is not None else "9999"
            session_key_material.extend(sorted(f"npz|{r['npz_path']}|{r['npz_mtime']}" for r in self.artifacts.index_spectrograms(force=True) if lo <= r["local_date"] <= hi))

        data_fp = data_fingerprint(analysis_id=analysis_obj.id, version=analysis_obj.version, params=merged_params, session_cache_keys=session_key_material)
        stamp = datetime.now().strftime("%Y-%m-%d")
        out_dir = Path(output_dir) if output_dir is not None else self.outputs_root / analysis_obj.id / f"{stamp}_{analysis_obj.id}"
        out_dir.mkdir(parents=True, exist_ok=True)

        cached = self.result_cache.load_result(analysis_obj.id, data_fp) if self.result_cache.has_data(analysis_obj.id, data_fp) else None
        from_cache = cached is not None
        if cached is not None:
            result = cached
        else:
            ctx = CohortContext(sessions=refs, metrics=metrics, artifacts=self.artifacts, params=merged_params, output_dir=out_dir, spec=cohort_spec, catalog=self.catalog)
            result = analysis_obj.compute(ctx)
            self.result_cache.save_result(analysis_obj.id, data_fp, result, extra_meta={"n_sessions": len(refs), "timezone": cohort_spec.timezone_name})

        # Always materialize tables into the user-facing output_dir
        csv_paths: Dict[str, Path] = {}
        for name, df in (result.tables or {}).items():
            p = out_dir / f"{name}.csv"
            pd.DataFrame(df).to_csv(p, index=False)
            csv_paths[name] = p
        ## END for name, df in (result.tables or {}).items()...

        viz_fp = viz_fingerprint(data_fp=data_fp, viz_version=analysis_obj.viz_version, export_pngs=export_pngs, export_html=export_html)
        png_paths: List[Path] = []
        html_path: Optional[Path] = None
        viz_cached = (not refresh_viz) and self.result_cache.has_viz(analysis_obj.id, data_fp, viz_fp)
        if viz_cached:
            man = self.result_cache.load_viz_manifest(analysis_obj.id, data_fp, viz_fp) or {}
            png_paths = [Path(p) for p in (man.get("png_paths") or [])]
            html_path = Path(man["html_path"]) if man.get("html_path") else None
            # Copy into out_dir if needed
            plots_dir = out_dir / "plots"
            plots_dir.mkdir(parents=True, exist_ok=True)
            for src in png_paths:
                if src.is_file() and src.parent != plots_dir:
                    dest = plots_dir / src.name
                    if not dest.exists():
                        shutil.copy2(src, dest)
            ## END for src in png_paths...

        else:
            if export_pngs:
                png_paths = list(analysis_obj.render_figures(result, out_dir=out_dir, params=merged_params) or [])
            if export_html:
                layout = analysis_obj.build_interactive(result, params=merged_params)
                if layout is not None:
                    html_path = save_panel_html(layout, out_dir / f"{analysis_obj.id}_report.html", title=analysis_obj.id)
            # Persist viz under cache (copy plots)
            viz_dir = self.result_cache.viz_dir(analysis_obj.id, data_fp, viz_fp)
            cached_pngs: List[Path] = []
            for src in png_paths:
                if src.is_file():
                    dest = viz_dir / "plots" / src.name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dest)
                    cached_pngs.append(dest)
            ## END for src in png_paths...

            cached_html = None
            if html_path is not None and html_path.is_file():
                cached_html = viz_dir / html_path.name
                shutil.copy2(html_path, cached_html)
            self.result_cache.save_viz_manifest(analysis_obj.id, data_fp, viz_fp, png_paths=cached_pngs, html_path=cached_html)

        return {
            "analysis_id": analysis_obj.id,
            "result": result,
            "csv_paths": csv_paths,
            "png_paths": png_paths,
            "html_path": html_path,
            "output_dir": out_dir,
            "data_fingerprint": data_fp,
            "viz_fingerprint": viz_fp,
            "from_cache": from_cache,
            "viz_from_cache": viz_cached,
            "ensure": ensure_info,
            "n_sessions": len(refs),
            "params": merged_params,
            "spec": cohort_spec,
        }


__all__ = ["CohortRunner"]
