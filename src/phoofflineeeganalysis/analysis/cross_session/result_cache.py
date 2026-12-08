"""Content-addressed cohort result (tables) + viz artifact cache."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

import pandas as pd

from phoofflineeeganalysis.analysis.cross_session.protocol import CohortResult


def sha16(payload: str) -> str:
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def params_digest(params: Mapping[str, Any]) -> str:
    return sha16(json.dumps(dict(params), sort_keys=True, default=str))


def data_fingerprint(*, analysis_id: str, version: str, params: Mapping[str, Any], session_cache_keys: Sequence[str]) -> str:
    keys_part = "|".join(sorted(str(k) for k in session_cache_keys))
    payload = f"{analysis_id}|{version}|{params_digest(params)}|{keys_part}"
    return sha16(payload)


def viz_fingerprint(*, data_fp: str, viz_version: str, export_pngs: bool, export_html: bool) -> str:
    payload = f"{data_fp}|{viz_version}|png={int(export_pngs)}|html={int(export_html)}"
    return sha16(payload)


class CohortResultCache:
    """Filesystem cache: ``{root}/{analysis_id}/{data_fp}/`` tables + ``viz/{viz_fp}/``."""

    def __init__(self, root: Union[str, Path]):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)


    def analysis_dir(self, analysis_id: str, data_fp: str) -> Path:
        d = self.root.joinpath(str(analysis_id), str(data_fp))
        d.mkdir(parents=True, exist_ok=True)
        return d


    def viz_dir(self, analysis_id: str, data_fp: str, viz_fp: str) -> Path:
        d = self.analysis_dir(analysis_id, data_fp).joinpath("viz", str(viz_fp))
        d.mkdir(parents=True, exist_ok=True)
        return d


    def manifest_path(self, analysis_id: str, data_fp: str) -> Path:
        return self.analysis_dir(analysis_id, data_fp) / "manifest.json"


    def has_data(self, analysis_id: str, data_fp: str) -> bool:
        return self.manifest_path(analysis_id, data_fp).is_file()


    def save_result(self, analysis_id: str, data_fp: str, result: CohortResult, *, extra_meta: Optional[Mapping[str, Any]] = None) -> Path:
        d = self.analysis_dir(analysis_id, data_fp)
        table_paths: Dict[str, str] = {}
        for name, df in (result.tables or {}).items():
            safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in str(name))
            csv_path = d / f"{safe}.csv"
            pd.DataFrame(df).to_csv(csv_path, index=False)
            table_paths[str(name)] = csv_path.name
        ## END for name, df in (result.tables or {}).items()...

        manifest = {
            "analysis_id": analysis_id,
            "data_fingerprint": data_fp,
            "tables": table_paths,
            "meta": dict(result.meta or {}),
        }
        if extra_meta:
            manifest["extra"] = dict(extra_meta)
        self.manifest_path(analysis_id, data_fp).write_text(json.dumps(manifest, indent=2, sort_keys=True, default=str), encoding="utf-8")
        return d


    def load_result(self, analysis_id: str, data_fp: str) -> Optional[CohortResult]:
        man_p = self.manifest_path(analysis_id, data_fp)
        if not man_p.is_file():
            return None
        try:
            manifest = json.loads(man_p.read_text(encoding="utf-8"))
        except Exception:
            return None
        d = self.analysis_dir(analysis_id, data_fp)
        tables: Dict[str, pd.DataFrame] = {}
        for name, fname in (manifest.get("tables") or {}).items():
            csv_path = d / str(fname)
            if csv_path.is_file():
                tables[str(name)] = pd.read_csv(csv_path)
        ## END for name, fname in (manifest.get("tables") or {}).items()...

        return CohortResult(tables=tables, meta=dict(manifest.get("meta") or {}))


    def viz_manifest_path(self, analysis_id: str, data_fp: str, viz_fp: str) -> Path:
        return self.viz_dir(analysis_id, data_fp, viz_fp) / "viz_manifest.json"


    def has_viz(self, analysis_id: str, data_fp: str, viz_fp: str) -> bool:
        return self.viz_manifest_path(analysis_id, data_fp, viz_fp).is_file()


    def save_viz_manifest(self, analysis_id: str, data_fp: str, viz_fp: str, *, png_paths: Sequence[Union[str, Path]], html_path: Optional[Union[str, Path]] = None) -> Path:
        d = self.viz_dir(analysis_id, data_fp, viz_fp)
        man = {
            "viz_fingerprint": viz_fp,
            "png_paths": [str(Path(p)) for p in png_paths],
            "html_path": str(html_path) if html_path is not None else None,
        }
        path = self.viz_manifest_path(analysis_id, data_fp, viz_fp)
        path.write_text(json.dumps(man, indent=2, sort_keys=True), encoding="utf-8")
        return path


    def load_viz_manifest(self, analysis_id: str, data_fp: str, viz_fp: str) -> Optional[Dict[str, Any]]:
        path = self.viz_manifest_path(analysis_id, data_fp, viz_fp)
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None


__all__ = [
    "sha16",
    "params_digest",
    "data_fingerprint",
    "viz_fingerprint",
    "CohortResultCache",
]
