"""On-disk layout for behavior results.

    <root>/videos/<video_stem>_<key8>/manifest.json
    <root>/videos/<video_stem>_<key8>/<extractor_id>.parquet      (one row per sampled frame)
    <root>/days/<YYYY-MM-DD>/intervals.parquet                    (INTERVAL_COLUMNS)
    <root>/days/<YYYY-MM-DD>/timeseries.parquet                   (TIMESERIES_COLUMNS, long format)
    <root>/days/<YYYY-MM-DD>/manifest.json

``key8`` hashes (resolved path, size, mtime, sample_fps, resize_max), so a re-encoded/rewritten file or
different sampling gets a fresh directory; per-extractor files are reused while their version+params digest matches.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

import pandas as pd

from phoofflineeeganalysis.behavior_video.intervals import empty_intervals_df, empty_timeseries_df
from phoofflineeeganalysis.behavior_video.timeutils import parse_day, utc_now_iso


def default_behavior_output_root() -> Path:
    from phoofflineeeganalysis.offline_data_manager.app_paths import default_repo_root

    return default_repo_root().joinpath("output", "behavior_video")


def video_feature_key(video_path: Union[str, Path], file_size: Optional[int], mtime: Optional[float], sample_fps: float, resize_max: Optional[int], max_duration_s: Optional[float] = None) -> str:
    payload = {"path": str(Path(video_path).resolve()).lower(), "size": int(file_size) if file_size is not None else None, "mtime": round(float(mtime), 3) if mtime is not None else None, "sample_fps": float(sample_fps), "resize_max": int(resize_max) if resize_max else None}
    if max_duration_s:
        payload["max_duration_s"] = float(max_duration_s)
    payload = json.dumps(payload, sort_keys=True)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


class BehaviorStore:
    def __init__(self, root: Optional[Union[str, Path]] = None):
        self.root = Path(root) if root else default_behavior_output_root()


    def video_dir(self, video_path: Union[str, Path], feature_key: str) -> Path:
        return self.root.joinpath("videos", f"{Path(video_path).stem}_{feature_key[:8]}")


    def day_dir(self, day: Any) -> Path:
        return self.root.joinpath("days", parse_day(day).isoformat())


    @classmethod
    def _read_json(cls, path: Path) -> Dict[str, Any]:
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}


    @classmethod
    def _write_json(cls, path: Path, data: Mapping[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(dict(data), indent=2, default=str, sort_keys=True), encoding="utf-8")
        tmp.replace(path)


    def read_video_manifest(self, vdir: Path) -> Dict[str, Any]:
        return self._read_json(vdir.joinpath("manifest.json"))


    def cached_extractors(self, vdir: Path) -> Dict[str, str]:
        """``{extractor_id: params_digest}`` for extractor feature files present on disk."""
        manifest = self.read_video_manifest(vdir)
        out: Dict[str, str] = {}
        for eid, meta in (manifest.get("extractors") or {}).items():
            if vdir.joinpath(f"{eid}.parquet").exists():
                out[eid] = str(meta.get("params_digest", ""))
        ## END for eid, meta in (manifest.get("extractors") or {}).items()...

        return out


    def write_extractor_features(self, vdir: Path, extractor_id: str, df: pd.DataFrame, *, version: str, params_digest: str, params: Mapping[str, Any], video_meta: Mapping[str, Any]) -> Path:
        vdir.mkdir(parents=True, exist_ok=True)
        out = vdir.joinpath(f"{extractor_id}.parquet")
        tmp = out.with_suffix(".parquet.tmp")
        df.to_parquet(tmp, index=False)
        tmp.replace(out)
        manifest = self.read_video_manifest(vdir)
        manifest.update({k: v for k, v in dict(video_meta).items()})
        exts = dict(manifest.get("extractors") or {})
        exts[extractor_id] = {"version": version, "params_digest": params_digest, "params": dict(params), "n_rows": int(len(df)), "computed_at": utc_now_iso()}
        manifest["extractors"] = exts
        self._write_json(vdir.joinpath("manifest.json"), manifest)
        return out


    def load_video_features(self, vdir: Path, extractor_ids: Optional[Sequence[str]] = None) -> Optional[pd.DataFrame]:
        """Join per-extractor tables on ``frame_idx``; ``attrs['extractor_ids']`` lists what was loaded."""
        cached = self.cached_extractors(vdir)
        ids = [e for e in (extractor_ids if extractor_ids is not None else list(cached)) if e in cached]
        if not ids:
            return None
        merged: Optional[pd.DataFrame] = None
        for eid in ids:
            part = pd.read_parquet(vdir.joinpath(f"{eid}.parquet"))
            if merged is None:
                merged = part
            else:
                extra = [c for c in part.columns if c not in merged.columns or c == "frame_idx"]
                merged = merged.merge(part[extra], on="frame_idx", how="outer")
        ## END for eid in ids...

        merged = merged.sort_values("t_unix", kind="stable").reset_index(drop=True)
        merged.attrs["extractor_ids"] = list(ids)
        return merged


    def write_day(self, day: Any, intervals: pd.DataFrame, timeseries: pd.DataFrame, manifest: Mapping[str, Any]) -> Path:
        ddir = self.day_dir(day)
        ddir.mkdir(parents=True, exist_ok=True)
        for name, df in (("intervals", intervals), ("timeseries", timeseries)):
            out = ddir.joinpath(f"{name}.parquet")
            tmp = out.with_suffix(".parquet.tmp")
            df.to_parquet(tmp, index=False)
            tmp.replace(out)
        ## END for name, df in (("intervals", intervals), ("timeseries", timeseries))...

        self._write_json(ddir.joinpath("manifest.json"), {**dict(manifest), "written_at": utc_now_iso()})
        return ddir


    def load_day(self, day: Any) -> Tuple[pd.DataFrame, pd.DataFrame, Dict[str, Any]]:
        ddir = self.day_dir(day)
        ipath, tpath = ddir.joinpath("intervals.parquet"), ddir.joinpath("timeseries.parquet")
        intervals = pd.read_parquet(ipath) if ipath.exists() else empty_intervals_df()
        timeseries = pd.read_parquet(tpath) if tpath.exists() else empty_timeseries_df()
        return intervals, timeseries, self._read_json(ddir.joinpath("manifest.json"))


    def has_day(self, day: Any) -> bool:
        return self.day_dir(day).joinpath("intervals.parquet").exists()


    def list_days(self) -> List[str]:
        days_root = self.root.joinpath("days")
        if not days_root.exists():
            return []
        return sorted(p.name for p in days_root.iterdir() if p.is_dir() and p.joinpath("intervals.parquet").exists())


__all__ = ["default_behavior_output_root", "video_feature_key", "BehaviorStore"]
