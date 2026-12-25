"""Persist and load batch computation artifacts (embeddings, arrays) keyed by cache_key_hex."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Union

import numpy as np

from phoofflineeeganalysis.offline_data_manager.app_paths import AppPaths, DEFAULT_PICKLED_DATA_PATH


def _resolved_pickled(paths: Optional[AppPaths] = None) -> Path:
    if paths is not None:
        return paths.resolved_pickled_data_path()
    return Path(DEFAULT_PICKLED_DATA_PATH)


def default_artifact_root(paths: Optional[AppPaths] = None) -> Path:
    """Return ``{pickled_data_path}/computation_cache/batch_artifacts``.

    Uses the same pickled-root resolution as ``main_analyze_run`` / ODM compute so
    Batch Lab loads artifacts from where Ensure Computed wrote them.
    """
    root = _resolved_pickled(paths).joinpath("computation_cache", "batch_artifacts")
    root.mkdir(parents=True, exist_ok=True)
    return root


def default_node_cache_root(paths: Optional[AppPaths] = None) -> Path:
    return _resolved_pickled(paths).joinpath("computation_cache", "node_cache")


_COGNITIVE_SPECTRAL_ARRAY_KEYS = (
    "aperiodic_exponent",
    "aperiodic_offset",
    "iaf_hz",
    "alpha_power",
    "beta_power",
    "alpha_beta_ratio",
    "posterior_alpha_suppression_db",
)


class BatchArtifactStore:
    """Filesystem store for cache-addressed batch results (``.npz`` + sidecar meta JSON)."""

    def __init__(self, root: Optional[Union[str, Path]] = None, *, paths: Optional[AppPaths] = None):
        self.root = Path(root) if root is not None else default_artifact_root(paths)
        self.root.mkdir(parents=True, exist_ok=True)
        self.paths = paths


    def artifact_dir(self, node_id: str) -> Path:
        d = self.root.joinpath(str(node_id))
        d.mkdir(parents=True, exist_ok=True)
        return d


    def npz_path(self, node_id: str, cache_key_hex: str) -> Path:
        return self.artifact_dir(node_id).joinpath(f"{cache_key_hex}.npz")


    def meta_path(self, node_id: str, cache_key_hex: str) -> Path:
        return self.artifact_dir(node_id).joinpath(f"{cache_key_hex}.meta.json")


    def has(self, node_id: str, cache_key_hex: str) -> bool:
        return self.npz_path(node_id, cache_key_hex).is_file()


    def save(self, node_id: str, cache_key_hex: str, result: Mapping[str, Any], *, xdf_path: Optional[Union[str, Path]] = None, extra_meta: Optional[Mapping[str, Any]] = None) -> Path:
        """Save a node result dict. Supports ``eeg_manifold``-shaped payloads (times/embedding/...)."""
        key = str(cache_key_hex)
        nid = str(node_id)
        npz = self.npz_path(nid, key)
        arrays: Dict[str, Any] = {}
        meta: Dict[str, Any] = {"node_id": nid, "cache_key_hex": key}
        if xdf_path is not None:
            meta["xdf_path"] = str(Path(xdf_path))
        if extra_meta:
            meta.update(dict(extra_meta))

        if "times" in result:
            arrays["times"] = np.asarray(result["times"], dtype=float)
        if "embedding" in result:
            arrays["embedding"] = np.asarray(result["embedding"], dtype=float)
        if "component_names" in result:
            names = [str(x) for x in list(result["component_names"])]
            meta["component_names"] = names
            # Store as fixed unicode array for npz
            arrays["component_names"] = np.asarray(names, dtype="U64")
        if "config_dict" in result and isinstance(result["config_dict"], Mapping):
            meta["config_dict"] = dict(result["config_dict"])
        if "n_windows" in result:
            meta["n_windows"] = int(result["n_windows"])
        for ck in _COGNITIVE_SPECTRAL_ARRAY_KEYS:
            if ck in result:
                arrays[ck] = np.asarray(result[ck], dtype=float)

        # Generic: stash JSON-serializable leftovers under meta["scalars"]
        scalars: Dict[str, Any] = {}
        for k, v in result.items():
            if k in ("times", "embedding", "component_names", "config_dict", *_COGNITIVE_SPECTRAL_ARRAY_KEYS):
                continue
            if isinstance(v, (int, float, str, bool, type(None))):
                scalars[k] = v
        ## END for k, v in result.items()...

        if scalars:
            meta["scalars"] = scalars

        np.savez_compressed(npz, **arrays)
        self.meta_path(nid, key).write_text(json.dumps(meta, indent=2, sort_keys=True, default=str), encoding="utf-8")
        return npz


    def load(self, node_id: str, cache_key_hex: str) -> Optional[Dict[str, Any]]:
        """Load artifact dict or None if missing."""
        npz = self.npz_path(node_id, cache_key_hex)
        if not npz.is_file():
            return None
        data = np.load(npz, allow_pickle=False)
        out: Dict[str, Any] = {}
        if "times" in data.files:
            out["times"] = np.asarray(data["times"], dtype=float)
        if "embedding" in data.files:
            out["embedding"] = np.asarray(data["embedding"], dtype=float)
        for ck in _COGNITIVE_SPECTRAL_ARRAY_KEYS:
            if ck in data.files:
                out[ck] = np.asarray(data[ck], dtype=float)
        if "component_names" in data.files:
            out["component_names"] = [str(x) for x in data["component_names"].tolist()]
        meta_p = self.meta_path(node_id, cache_key_hex)
        if meta_p.is_file():
            try:
                meta = json.loads(meta_p.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
            if "component_names" in meta and "component_names" not in out:
                out["component_names"] = list(meta["component_names"])
            if "config_dict" in meta:
                out["config_dict"] = meta["config_dict"]
            if "n_windows" in meta:
                out["n_windows"] = meta["n_windows"]
            if "xdf_path" in meta:
                out["xdf_path"] = meta["xdf_path"]
            if isinstance(meta.get("scalars"), dict):
                out.update(meta["scalars"])
        if "n_windows" not in out and "times" in out:
            out["n_windows"] = int(len(out["times"]))
        return out


    def save_from_graph_result(self, node_id: str, cache_key_hex: str, result: Any, *, xdf_path: Optional[Union[str, Path]] = None) -> Optional[Path]:
        """Save if *result* looks like a mapping with array fields; else no-op."""
        if not isinstance(result, Mapping):
            return None
        if "embedding" not in result and "times" not in result:
            # Still save scalar-ish dicts into meta-only via empty arrays
            if not any(isinstance(v, (int, float, str, bool)) for v in result.values()):
                return None
        return self.save(node_id, cache_key_hex, result, xdf_path=xdf_path)


__all__ = [
    "BatchArtifactStore",
    "default_artifact_root",
    "default_node_cache_root",
]
