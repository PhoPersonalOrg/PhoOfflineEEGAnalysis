"""Shared Batch Analysis Lab API — usable from Qt console and Jupyter."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Union

import pandas as pd
from phopymnehelper.analysis.computations.cache import DiskComputationCache
from phopymnehelper.analysis.computations.protocol import SessionFingerprint

from phoofflineeeganalysis.batch_lab.artifact_store import BatchArtifactStore, default_node_cache_root
from phoofflineeeganalysis.offline_data_manager.app_paths import AppPaths
from phoofflineeeganalysis.offline_data_manager.computation_recipe import (
    effective_goals,
    expected_cache_keys_for_session,
    recipe_from_process_defaults,
)
from phoofflineeeganalysis.offline_data_manager.service import OfflineDataManagerService


def _norm_session_record(item: Union[Dict[str, Any], str, Path]) -> Dict[str, Any]:
    if isinstance(item, dict):
        rec = dict(item)
        raw = rec.get("xdf_path") or rec.get("path")
        if raw:
            p = Path(str(raw))
            rec["xdf_path"] = str(p)
            rec.setdefault("path", str(p))
            rec.setdefault("filename", p.name)
        rec.setdefault("kind", "session")
        return rec
    p = Path(item)
    return {"kind": "session", "xdf_path": str(p), "path": str(p), "filename": p.name}


@dataclass
class BatchLabContext:
    """In-memory lab handle bound to an Offline Data Manager service + session selection."""

    service: OfflineDataManagerService
    selection: List[Dict[str, Any]] = field(default_factory=list)
    artifact_store: Optional[BatchArtifactStore] = None
    active_node_id: str = "eeg_manifold"

    def __post_init__(self) -> None:
        if self.artifact_store is None:
            self.artifact_store = BatchArtifactStore(paths=self.service.paths)
        self.selection = [_norm_session_record(r) for r in self.selection]


    @classmethod
    def from_service(cls, service: OfflineDataManagerService, selection: Optional[Sequence[Union[Dict[str, Any], str, Path]]] = None, **kwargs: Any) -> "BatchLabContext":
        return cls(service=service, selection=[_norm_session_record(r) for r in (selection or [])], **kwargs)


    @classmethod
    def from_paths(cls, paths: Optional[AppPaths] = None, selection: Optional[Sequence[Union[Dict[str, Any], str, Path]]] = None, **kwargs: Any) -> "BatchLabContext":
        svc = OfflineDataManagerService(paths=paths)
        return cls.from_service(svc, selection=selection, **kwargs)


    @property
    def paths(self) -> AppPaths:
        return self.service.paths


    @property
    def recipe(self) -> Dict[str, Any]:
        return recipe_from_process_defaults(self.paths.process_defaults)


    @property
    def goals(self) -> List[str]:
        return list(effective_goals(self.recipe))


    def set_selection(self, records_or_paths: Sequence[Union[Dict[str, Any], str, Path]]) -> None:
        self.selection = [_norm_session_record(r) for r in records_or_paths]


    def selected_xdf_paths(self) -> List[Path]:
        out: List[Path] = []
        for rec in self.selection:
            raw = rec.get("xdf_path") or rec.get("path")
            if raw:
                out.append(Path(str(raw)))
        ## END for rec in self.selection...

        return out


    def sessions_dataframe(self) -> pd.DataFrame:
        """Catalog rows for the current selection (empty DF if none)."""
        paths = {str(p.resolve()) for p in self.selected_xdf_paths()}
        df = self.service.session_catalog.load_calendar_dataframe()
        if len(df) == 0 or not paths:
            return df.iloc[0:0].copy() if len(df) else df
        mask = df["xdf_path"].map(lambda p: str(Path(str(p)).resolve()) in paths if pd.notna(p) else False)
        return df.loc[mask].copy()


    def _session_fingerprint(self, xdf_path: Path) -> SessionFingerprint:
        mtime = xdf_path.stat().st_mtime if xdf_path.is_file() else None
        return SessionFingerprint.from_path(xdf_path, mtime=mtime)


    def expected_keys(self, xdf_path: Union[str, Path], *, goals: Optional[Sequence[str]] = None) -> Dict[str, Dict[str, Any]]:
        path = Path(xdf_path)
        g = list(goals) if goals is not None else self.goals
        return expected_cache_keys_for_session(self._session_fingerprint(path), recipe=self.recipe, goals=g)


    def coverage(self, xdf_path: Optional[Union[str, Path]] = None, *, node_id: Optional[str] = None) -> Dict[str, Any]:
        """Recipe coverage for one path or aggregate gaps across selection.

        Aggregate results include both provenance completeness and whether a
        **loadable** artifact/cache blob exists (needed for Batch Lab viewers).
        """
        if xdf_path is not None:
            path = Path(xdf_path)
            expected = self.expected_keys(path)
            goals = [node_id] if node_id else self.goals
            # Filter expected to requested goals for node-focused coverage
            if node_id:
                expected = {k: v for k, v in expected.items() if k == node_id}
            cov = self.service.session_catalog.computation_coverage(path, expected, required_goals=goals)
            if node_id:
                cov["loadable"] = self.has_loadable_result(path, node_id)
            return cov

        missing_sessions: List[str] = []
        stale_sessions: List[str] = []
        complete_sessions: List[str] = []
        loadable_sessions: List[str] = []
        unloadable_sessions: List[str] = []
        for p in self.selected_xdf_paths():
            cov = self.coverage(p, node_id=node_id)
            name = p.name
            loadable = bool(cov.get("loadable")) if node_id else (self.has_loadable_result(p, node_id) if node_id else False)
            if node_id is None:
                # Full-recipe aggregate: treat provenance-complete as complete
                if cov.get("complete"):
                    complete_sessions.append(name)
                elif cov.get("stale"):
                    stale_sessions.append(name)
                else:
                    missing_sessions.append(name)
            else:
                if loadable:
                    loadable_sessions.append(name)
                    complete_sessions.append(name)
                elif cov.get("complete"):
                    # Provenance says done, but no artifact/cache blob to plot
                    unloadable_sessions.append(name)
                    complete_sessions.append(name)
                elif cov.get("stale"):
                    stale_sessions.append(name)
                else:
                    missing_sessions.append(name)
        ## END for p in self.selected_xdf_paths()...

        return {
            "complete_sessions": complete_sessions,
            "missing_sessions": missing_sessions,
            "stale_sessions": stale_sessions,
            "loadable_sessions": loadable_sessions,
            "unloadable_sessions": unloadable_sessions,
            "n_selection": len(self.selection),
            "n_loadable": len(loadable_sessions),
            "node_id": node_id or "(recipe)",
        }


    def _provenance_keys_for_node(self, xdf_path: Path, node_id: str) -> List[str]:
        df = self.service.session_catalog.list_computations(xdf_path)
        if len(df) == 0 or "node_id" not in df.columns:
            return []
        rows = df[df["node_id"] == node_id]
        if len(rows) == 0:
            return []
        if "computed_at" in rows.columns:
            rows = rows.sort_values("computed_at")
        return [str(k) for k in rows["cache_key_hex"].dropna().tolist()]


    def _candidate_cache_keys(self, xdf_path: Path, node_id: str) -> List[str]:
        """Ordered cache keys to try when loading a result (expected first, then provenance)."""
        keys: List[str] = []
        expected = self.expected_keys(xdf_path, goals=[node_id] if node_id in self.goals else self.goals)
        meta = expected.get(node_id)
        if meta and meta.get("cache_key_hex"):
            exp_key = str(meta["cache_key_hex"])
            cov = self.service.session_catalog.computation_coverage(xdf_path, {node_id: meta}, required_goals=[node_id])
            if node_id in (cov.get("present") or []):
                keys.append(exp_key)
        for k in self._provenance_keys_for_node(xdf_path, node_id):
            if k not in keys:
                keys.append(k)
        ## END for k in self._provenance_keys_for_node(xdf_path, node_id)...

        return keys


    def _lookup_cache_key(self, xdf_path: Path, node_id: str) -> Optional[str]:
        keys = self._candidate_cache_keys(xdf_path, node_id)
        return keys[0] if keys else None


    def _load_result_for_key(self, path: Path, nid: str, cache_key: str) -> Optional[Dict[str, Any]]:
        assert self.artifact_store is not None
        art = self.artifact_store.load(nid, cache_key)
        if art is not None:
            art.setdefault("xdf_path", str(path))
            art.setdefault("cache_key_hex", cache_key)
            art.setdefault("node_id", nid)
            return art

        node_cache = DiskComputationCache(default_node_cache_root(self.paths))
        blob = node_cache.get(cache_key)
        if blob is None:
            return None
        if isinstance(blob, Mapping):
            try:
                self.artifact_store.save_from_graph_result(nid, cache_key, blob, xdf_path=path)
            except Exception:
                pass
            out = dict(blob)
            out.setdefault("xdf_path", str(path))
            out.setdefault("cache_key_hex", cache_key)
            out.setdefault("node_id", nid)
            return out
        return {"value": blob, "xdf_path": str(path), "cache_key_hex": cache_key, "node_id": nid}


    def has_loadable_result(self, xdf_path: Union[str, Path], node_id: Optional[str] = None) -> bool:
        return self.load_result(xdf_path, node_id) is not None


    def load_result(self, xdf_path: Union[str, Path], node_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Load a node result: batch artifact store → disk node cache pickle."""
        nid = node_id or self.active_node_id
        path = Path(xdf_path)
        for cache_key in self._candidate_cache_keys(path, nid):
            loaded = self._load_result_for_key(path, nid, cache_key)
            if loaded is not None:
                return loaded
        ## END for cache_key in self._candidate_cache_keys(path, nid)...

        return None


    def load_results(self, node_id: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
        """Load results for all selected sessions; keys = xdf filename."""
        nid = node_id or self.active_node_id
        out: Dict[str, Dict[str, Any]] = {}
        for p in self.selected_xdf_paths():
            res = self.load_result(p, nid)
            if res is not None:
                out[p.name] = res
        ## END for p in self.selected_xdf_paths()...

        return out


    def manifold_dataframe(self, xdf_path: Union[str, Path]) -> Optional[pd.DataFrame]:
        """Convert an ``eeg_manifold`` result into a ``t`` + ``PC*`` DataFrame for plotting."""
        res = self.load_result(xdf_path, "eeg_manifold")
        if res is None:
            return None
        times = res.get("times")
        emb = res.get("embedding")
        names = list(res.get("component_names") or [])
        if times is None or emb is None:
            return None
        import numpy as np

        times_a = np.asarray(times, dtype=float)
        emb_a = np.asarray(emb, dtype=float)
        if emb_a.ndim != 2 or len(times_a) != emb_a.shape[0]:
            return None
        if not names:
            names = [f"PC{i+1}" for i in range(emb_a.shape[1])]
        data = {"t": times_a}
        for i, name in enumerate(names):
            if i < emb_a.shape[1]:
                data[str(name)] = emb_a[:, i]
        ## END for i, name in enumerate(names)...

        return pd.DataFrame(data)


    def ensure_computed(self, node_id: Optional[str] = None, *, progress: Optional[Any] = None, force_unloadable: bool = True) -> Any:
        """Run ODM compute for selected sessions missing/stale (or provenance-only without artifacts).

        When *force_unloadable* is True (default), sessions whose catalog provenance
        says the node is complete but no batch artifact / node-cache blob can be
        loaded are force-recomputed so Batch Lab viewers can plot them.
        """
        paths = self.selected_xdf_paths()
        if not paths:
            raise ValueError("No sessions selected")
        need: List[Path] = []
        force_goals: List[str] = []
        nid = node_id
        unloadable_names: List[str] = []
        for p in paths:
            cov = self.coverage(p, node_id=nid)
            loadable = bool(cov.get("loadable")) if nid else True
            if not cov.get("complete"):
                need.append(p)
            elif force_unloadable and nid and not loadable:
                need.append(p)
                unloadable_names.append(p.name)
                if nid not in force_goals:
                    force_goals.append(nid)
        ## END for p in paths...

        if not need:
            return {"skipped": True, "n": 0, "reason": "all_loadable" if nid else "all_complete"}
        call_kw: Dict[str, Any] = {}
        if force_goals:
            call_kw["force_computation_goals"] = force_goals
        result = self.service.compute_sessions(need, progress=progress, **call_kw)
        return {
            "skipped": False,
            "n": len(need),
            "forced_unloadable": unloadable_names,
            "force_goals": force_goals,
            "result": result,
        }


    def save_artifact(self, xdf_path: Union[str, Path], node_id: str, result: Mapping[str, Any], cache_key_hex: str) -> Path:
        assert self.artifact_store is not None
        return self.artifact_store.save(node_id, cache_key_hex, result, xdf_path=xdf_path)


    def to_snapshot(self) -> Dict[str, Any]:
        """Serialize enough state to rebuild this lab in Jupyter."""
        return {
            "version": 1,
            "created_at": datetime.utcnow().isoformat() + "Z",
            "active_node_id": self.active_node_id,
            "selection": [
                {
                    "xdf_path": r.get("xdf_path") or r.get("path"),
                    "filename": r.get("filename"),
                    "status": r.get("status"),
                }
                for r in self.selection
            ],
            "process_defaults": dict(self.paths.process_defaults),
            "paths": {
                "pickled_data_path": self.paths.pickled_data_path.as_posix() if self.paths.pickled_data_path else "",
                "session_catalog_path": self.paths.resolved_session_catalog_path().as_posix(),
                "lab_recorder_dirs": [p.as_posix() for p in self.paths.lab_recorder_dirs],
            },
        }


    def write_snapshot(self, path: Union[str, Path]) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.to_snapshot(), indent=2, sort_keys=True, default=str), encoding="utf-8")
        return target


    def run_cross_session(self, analysis_id: str, *, days: Optional[int] = None, params: Optional[Mapping[str, Any]] = None, export_pngs: bool = True, export_html: bool = True, refresh_viz: bool = False, skip_ensure: bool = False, output_dir: Optional[Union[str, Path]] = None, progress: Optional[Any] = None, create_viewer: bool = False) -> Dict[str, Any]:
        """Run a registered cross-session analysis on the current selection or a date window.

        When the lab has a non-empty selection, those XDF paths are passed as the cohort allowlist.
        Otherwise ``days`` (default 92) selects via SessionCatalog local-date window.
        Returns ``viewer_class`` when defined; set *create_viewer*=True to also instantiate a Qt widget (requires QApplication).
        """
        from phoofflineeeganalysis.analysis.cross_session.cohort_runner import CohortRunner
        from phoofflineeeganalysis.analysis.cross_session.protocol import CohortSpec
        from phoofflineeeganalysis.analysis.cross_session.registry import ensure_default_analyses, get_analysis

        ensure_default_analyses()
        analysis = get_analysis(str(analysis_id))
        merged = dict(params or {})
        if days is not None:
            merged.setdefault("days", int(days))
        elif "days" not in merged and not self.selected_xdf_paths():
            merged.setdefault("days", 92)

        selected = self.selected_xdf_paths()
        spec = None
        if selected:
            merged["xdf_paths"] = selected
            spec = CohortSpec(xdf_paths=tuple(selected), timezone_name=str(merged.get("timezone", "America/Los_Angeles")))

        runner = CohortRunner(service=self.service, paths=self.paths)
        out = runner.ensure_and_run(
            analysis,
            spec=spec,
            params=merged,
            output_dir=output_dir,
            export_pngs=export_pngs,
            export_html=export_html,
            refresh_viz=refresh_viz,
            skip_ensure=skip_ensure,
            progress=progress,
        )
        viewer_cls = analysis.viewer_class()
        viewer = None
        if create_viewer and viewer_cls is not None:
            try:
                from PyQt5.QtWidgets import QApplication

                if QApplication.instance() is not None:
                    viewer = viewer_cls()
                    viewer.set_result(out.get("result"))
            except Exception:
                viewer = None
        out["viewer"] = viewer
        out["viewer_class"] = viewer_cls
        return out


    @classmethod
    def from_snapshot(cls, path: Union[str, Path]) -> "BatchLabContext":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        raw_paths = data.get("paths") or {}
        pickled = raw_paths.get("pickled_data_path") or None
        session_db = raw_paths.get("session_catalog_path") or None
        lab_dirs = raw_paths.get("lab_recorder_dirs") or []
        paths = AppPaths(
            lab_recorder_dirs=[Path(p) for p in lab_dirs] if lab_dirs else None,
            pickled_data_path=Path(pickled) if pickled else None,
            session_catalog_path=Path(session_db) if session_db else None,
            process_defaults=data.get("process_defaults"),
        )
        selection = data.get("selection") or []
        lab = cls.from_paths(paths, selection=selection, active_node_id=str(data.get("active_node_id") or "eeg_manifold"))
        return lab


__all__ = [
    "BatchLabContext",
]
