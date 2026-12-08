"""Lazy / one-at-a-time accessors for heavy per-session artifacts (NPZ spectrograms, batch artifacts)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple, Union
from zoneinfo import ZoneInfo

import numpy as np

from phoofflineeeganalysis.analysis.cross_session.protocol import DEFAULT_TIMEZONE, SessionRef
from phoofflineeeganalysis.batch_lab.artifact_store import BatchArtifactStore
from phoofflineeeganalysis.offline_data_manager.app_paths import AppPaths

NPZ_TS_RE = re.compile(r"spectrograms_(\d{4}-\d{2}-\d{2})T(\d{2})-(\d{2})-(\d{2})\.npz$")
XDF_TS_RE = re.compile(r"(\d{4}-\d{2}-\d{2})T(\d{2})(\d{2})(\d{2})")


class ArtifactAccessor:
    """Resolve and stream heavy session artifacts without loading the whole cohort."""

    def __init__(self, *, outputs_root: Optional[Union[str, Path]] = None, artifact_store: Optional[BatchArtifactStore] = None, paths: Optional[AppPaths] = None, timezone_name: str = DEFAULT_TIMEZONE):
        self.outputs_root = Path(outputs_root) if outputs_root is not None else None
        self.artifact_store = artifact_store if artifact_store is not None else BatchArtifactStore(paths=paths)
        self.paths = paths
        self.timezone_name = timezone_name
        self._npz_index: Optional[List[Dict[str, Any]]] = None


    def index_spectrograms(self, *, force: bool = False) -> List[Dict[str, Any]]:
        if self._npz_index is not None and not force:
            return self._npz_index
        root = self.outputs_root
        if root is None or not root.is_dir():
            self._npz_index = []
            return self._npz_index
        rows: List[Dict[str, Any]] = []
        for p in root.glob("*spectrograms_*.npz"):
            m = NPZ_TS_RE.search(p.name)
            if not m:
                continue
            meas_utc = datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}:{m.group(3)}:{m.group(4)}").replace(tzinfo=timezone.utc)
            meas_local = meas_utc.astimezone(ZoneInfo(self.timezone_name))
            rows.append({
                "npz_path": p,
                "npz_mtime": p.stat().st_mtime,
                "meas_date_utc": meas_utc,
                "local_date": meas_local.strftime("%Y-%m-%d"),
                "meas_date_local": meas_local.strftime("%Y-%m-%d %H:%M:%S"),
                "weekday": meas_local.weekday(),
                "weekday_name": meas_local.strftime("%A"),
                "stamp": f"{m.group(1)}T{m.group(2)}-{m.group(3)}-{m.group(4)}",
            })
        ## END for p in root.glob("*spectrograms_*.npz")...

        rows.sort(key=lambda r: (r["stamp"], r["npz_mtime"]))
        # Keep newest per stamp
        by_stamp: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            by_stamp[r["stamp"]] = r
        ## END for r in rows...

        self._npz_index = list(by_stamp.values())
        return self._npz_index


    def resolve_spectrogram_npz(self, session: Union[SessionRef, Path, str, Mapping[str, Any]]) -> Optional[Path]:
        """Best-effort match of a session to a spectrogram NPZ via timestamp stamp in the filename."""
        name = None
        if isinstance(session, SessionRef):
            name = session.xdf_filename
        elif isinstance(session, Mapping):
            name = session.get("xdf_filename") or Path(str(session.get("xdf_path") or session.get("path") or "")).name
        else:
            name = Path(session).name
        if not name:
            return None
        m = XDF_TS_RE.search(str(name))
        if not m:
            return None
        stamp = f"{m.group(1)}T{m.group(2)}-{m.group(3)}-{m.group(4)}"
        for row in self.index_spectrograms():
            if row["stamp"] == stamp:
                return Path(row["npz_path"])
        ## END for row in self.index_spectrograms()...

        return None


    def load_spectrogram(self, npz_path: Union[str, Path], *, mmap: bool = True) -> Optional[Dict[str, Any]]:
        """Load one spectrogram NPZ. Prefer mmap to avoid full copies when possible."""
        p = Path(npz_path)
        if not p.is_file():
            return None
        mmap_mode = "r" if mmap else None
        try:
            d = np.load(p, allow_pickle=True, mmap_mode=mmap_mode)
        except Exception:
            d = np.load(p, allow_pickle=True)
        if "s0_Sxx" not in d or "s0_freqs" not in d or "s0_times" not in d:
            return None
        out: Dict[str, Any] = {
            "npz_path": p,
            "Sxx": np.asarray(d["s0_Sxx"], dtype=float),
            "freqs": np.asarray(d["s0_freqs"], dtype=float),
            "times": np.asarray(d["s0_times"], dtype=float),
        }
        if "s0_meas_date_sec" in d:
            out["meas_date_sec"] = float(d["s0_meas_date_sec"])
        return out


    def iter_spectrogram_sessions(self, sessions: Sequence[Union[SessionRef, Path, str, Mapping[str, Any]]], *, mmap: bool = True) -> Iterator[Tuple[Any, Dict[str, Any]]]:
        """Yield ``(session, payload)`` one at a time; skips sessions without a resolvable NPZ."""
        for session in sessions:
            npz = self.resolve_spectrogram_npz(session)
            if npz is None:
                continue
            payload = self.load_spectrogram(npz, mmap=mmap)
            if payload is None:
                continue
            yield session, payload
        ## END for session in sessions...


    def load_batch_artifact(self, node_id: str, cache_key_hex: str) -> Optional[Dict[str, Any]]:
        return self.artifact_store.load(node_id, cache_key_hex)


    def iter_batch_artifacts(self, node_id: str, sessions: Sequence[SessionRef]) -> Iterator[Tuple[SessionRef, Dict[str, Any]]]:
        for session in sessions:
            key = session.cache_keys.get(node_id)
            if not key:
                continue
            payload = self.load_batch_artifact(node_id, key)
            if payload is None:
                continue
            yield session, payload
        ## END for session in sessions...


__all__ = [
    "NPZ_TS_RE",
    "XDF_TS_RE",
    "ArtifactAccessor",
]
