"""Head-motion intermediates in the shared computation-cache artifact store.

``head_motion_series`` is independent of the desk-floor threshold: sample angular
rate, gravity-removed acceleration, ``||a| - 1|``, the worn mask, and the 2 s
epoch table. ``head_motion_bouts`` is the bout table for one threshold. Session
scalars live separately in the feature store as ``head_motion_v1``.

Another analysis loads a recording with ``load_head_motion_series(xdf_path)``
and can recompute bouts at a different threshold without reading the XDF.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Union

import numpy as np

from phoofflineeeganalysis.analysis.cross_session.head_motion import series_cache_token
from phoofflineeeganalysis.batch_lab.artifact_store import default_artifact_root
from phoofflineeeganalysis.offline_data_manager.app_paths import AppPaths

SERIES_NODE_ID = "head_motion_series"
BOUTS_NODE_ID = "head_motion_bouts"

_SERIES_ARRAYS = (
    "motion_t",
    "ang_dps",
    "lin_g",
    "acc_dev",
    "worn",
    "epoch_t0",
    "epoch_t1",
    "epoch_ang_rms",
    "epoch_lin_rms",
    "epoch_acc_dev_rms",
    "epoch_n_contact",
    "epoch_median_cq",
    "epoch_eeg_std",
    "epoch_off",
)
_BOUT_ARRAYS = ("bout_t0", "bout_t1", "bout_kind", "bout_duration_s")
_EPOCH_META_KEYS = (
    "never_worn",
    "n_epochs",
    "off_head_fraction",
    "worn_sec",
    "off_head_sec",
    "terminal_off_sec",
    "mid_off_sec",
    "median_cq",
    "median_eeg_std_uv",
    "duration_s",
    "sfreq_hz",
    "motion_kind",
    "meas_date",
    "xdf_filename",
    "cq_legacy_nibble",
    "cq_broadcast_corrupt",
)


def artifact_key(xdf_path: Union[str, Path]) -> str:
    """Stable id for one resolved XDF path."""
    return hashlib.sha1(str(Path(xdf_path).resolve()).encode("utf-8")).hexdigest()[:20]


def series_dir(paths: Optional[AppPaths] = None, root: Optional[Union[str, Path]] = None) -> Path:
    base = Path(root) if root is not None else default_artifact_root(paths)
    folder = base / SERIES_NODE_ID
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def bouts_dir(paths: Optional[AppPaths] = None, root: Optional[Union[str, Path]] = None) -> Path:
    base = Path(root) if root is not None else default_artifact_root(paths)
    folder = base / BOUTS_NODE_ID
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def series_paths(xdf_path: Union[str, Path], *, paths: Optional[AppPaths] = None, root: Optional[Union[str, Path]] = None) -> tuple:
    key = artifact_key(xdf_path)
    folder = series_dir(paths, root)
    return folder / f"{key}.npz", folder / f"{key}.meta.json"


def bouts_paths(xdf_path: Union[str, Path], *, paths: Optional[AppPaths] = None, root: Optional[Union[str, Path]] = None) -> tuple:
    key = artifact_key(xdf_path)
    folder = bouts_dir(paths, root)
    return folder / f"{key}.npz", folder / f"{key}.meta.json"


def _write_meta(path: Path, payload: Mapping[str, Any]) -> None:
    path.write_text(json.dumps(dict(payload), indent=2, sort_keys=True, default=str), encoding="utf-8")


def _read_meta(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _npz_token(blob: np.lib.npyio.NpzFile) -> str:
    if "token" not in blob.files:
        return ""
    raw = blob["token"]
    if getattr(raw, "shape", None) == ():
        return str(raw.item())
    flat = np.asarray(raw).reshape(-1)
    return str(flat[0]) if flat.size else ""


def save_head_motion_series(xdf_path: Union[str, Path], prepared: Mapping[str, Any], *, meas_date: str, sfreq_hz: float, cq_legacy_nibble: int = 0, cq_broadcast_corrupt: int = 0, paths: Optional[AppPaths] = None, root: Optional[Union[str, Path]] = None) -> Path:
    """Write the threshold-free series and epoch table. Returns the ``.npz`` path."""
    epochs = prepared["epochs"]
    edges = np.asarray(epochs["edges"], dtype=np.float64)
    npz_path, meta_path = series_paths(xdf_path, paths=paths, root=root)
    token = series_cache_token()
    np.savez_compressed(
        npz_path,
        token=np.asarray(token),
        motion_t=np.asarray(prepared["motion_t"], dtype=np.float64),
        ang_dps=np.asarray(prepared["ang_dps"], dtype=np.float32),
        lin_g=np.asarray(prepared["lin_g"], dtype=np.float32),
        acc_dev=np.asarray(prepared["acc_dev"], dtype=np.float32),
        worn=np.asarray(prepared["worn"], dtype=np.uint8),
        epoch_t0=edges[:-1] if edges.size else np.zeros(0, dtype=np.float64),
        epoch_t1=edges[1:] if edges.size else np.zeros(0, dtype=np.float64),
        epoch_ang_rms=np.asarray(epochs["ang_rms"], dtype=np.float32),
        epoch_lin_rms=np.asarray(epochs["lin_rms"], dtype=np.float32),
        epoch_acc_dev_rms=np.asarray(epochs["acc_dev_rms"], dtype=np.float32),
        epoch_n_contact=np.asarray(epochs["n_contact"], dtype=np.int16),
        epoch_median_cq=np.asarray(epochs["median_cq"], dtype=np.float32),
        epoch_eeg_std=np.asarray(epochs["eeg_std"], dtype=np.float32),
        epoch_off=np.asarray(epochs["off_head"], dtype=np.uint8),
    )
    meta = {
        "node_id": SERIES_NODE_ID,
        "cache_key_hex": artifact_key(xdf_path),
        "xdf_path": str(Path(xdf_path).resolve()),
        "xdf_filename": Path(xdf_path).name,
        "meas_date": meas_date,
        "series_token": token,
        "sfreq_hz": float(sfreq_hz),
        "motion_kind": str(prepared.get("motion_kind") or ""),
        "never_worn": int(prepared.get("never_worn") or 0),
        "n_epochs": int(prepared.get("n_epochs") or 0),
        "off_head_fraction": prepared.get("off_head_fraction"),
        "worn_sec": prepared.get("worn_sec"),
        "off_head_sec": prepared.get("off_head_sec"),
        "terminal_off_sec": prepared.get("terminal_off_sec"),
        "mid_off_sec": prepared.get("mid_off_sec"),
        "median_cq": prepared.get("median_cq"),
        "median_eeg_std_uv": prepared.get("median_eeg_std_uv"),
        "duration_s": prepared.get("duration_s"),
        "cq_legacy_nibble": int(cq_legacy_nibble),
        "cq_broadcast_corrupt": int(cq_broadcast_corrupt),
        "arrays": list(_SERIES_ARRAYS),
    }
    _write_meta(meta_path, meta)
    return npz_path


def load_epoch_record(xdf_path: Union[str, Path], *, paths: Optional[AppPaths] = None, root: Optional[Union[str, Path]] = None, token: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Epoch table and headset-off bookkeeping, without reading the sample series."""
    npz_path, meta_path = series_paths(xdf_path, paths=paths, root=root)
    if not npz_path.is_file():
        return None
    expected = series_cache_token() if token is None else str(token)
    with np.load(npz_path, allow_pickle=False) as blob:
        if _npz_token(blob) != expected:
            return None
        record: Dict[str, Any] = {
            "epoch_ang_rms": np.asarray(blob["epoch_ang_rms"], dtype=np.float64),
            "epoch_lin_rms": np.asarray(blob["epoch_lin_rms"], dtype=np.float64),
            "epoch_acc_dev_rms": np.asarray(blob["epoch_acc_dev_rms"], dtype=np.float64) if "epoch_acc_dev_rms" in blob.files else np.zeros(0, dtype=np.float64),
            "epoch_off": np.asarray(blob["epoch_off"], dtype=np.uint8),
            "epoch_t0": np.asarray(blob["epoch_t0"], dtype=np.float64) if "epoch_t0" in blob.files else np.zeros(0, dtype=np.float64),
            "epoch_t1": np.asarray(blob["epoch_t1"], dtype=np.float64) if "epoch_t1" in blob.files else np.zeros(0, dtype=np.float64),
            "epoch_n_contact": np.asarray(blob["epoch_n_contact"], dtype=np.int16) if "epoch_n_contact" in blob.files else np.zeros(0, dtype=np.int16),
            "epoch_median_cq": np.asarray(blob["epoch_median_cq"], dtype=np.float64) if "epoch_median_cq" in blob.files else np.zeros(0, dtype=np.float64),
            "epoch_eeg_std": np.asarray(blob["epoch_eeg_std"], dtype=np.float64) if "epoch_eeg_std" in blob.files else np.zeros(0, dtype=np.float64),
            "series_npz": str(npz_path),
        }
    meta = _read_meta(meta_path)
    if meta.get("series_token") not in (None, "", expected):
        return None
    for key in _EPOCH_META_KEYS:
        if key in meta:
            record[key] = meta[key]
    ## END for key in _EPOCH_META_KEYS...

    record["path"] = Path(xdf_path).resolve()
    return record


def load_head_motion_series(xdf_path: Union[str, Path], *, paths: Optional[AppPaths] = None, root: Optional[Union[str, Path]] = None) -> Optional[Dict[str, Any]]:
    """Sample series plus the epoch record. ``None`` when the cache is missing or stale."""
    record = load_epoch_record(xdf_path, paths=paths, root=root)
    if record is None:
        return None
    npz_path, _meta_path = series_paths(xdf_path, paths=paths, root=root)
    with np.load(npz_path, allow_pickle=False) as blob:
        record["motion_t"] = np.asarray(blob["motion_t"], dtype=np.float64)
        record["ang_dps"] = np.asarray(blob["ang_dps"], dtype=np.float64)
        record["lin_g"] = np.asarray(blob["lin_g"], dtype=np.float64)
        record["acc_dev"] = np.asarray(blob["acc_dev"], dtype=np.float64) if "acc_dev" in blob.files else np.full(record["motion_t"].shape[0], np.nan)
        record["worn"] = np.asarray(blob["worn"], dtype=bool)
    return record


def save_head_motion_bouts(xdf_path: Union[str, Path], intervals: Mapping[str, np.ndarray], *, ang_threshold_dps: float, acc_threshold_g: float, params_digest: str, paths: Optional[AppPaths] = None, root: Optional[Union[str, Path]] = None) -> Path:
    """Write bout intervals for one desk-floor threshold. Returns the ``.npz`` path."""
    npz_path, meta_path = bouts_paths(xdf_path, paths=paths, root=root)
    np.savez_compressed(
        npz_path,
        token=np.asarray(params_digest),
        bout_t0=np.asarray(intervals.get("bout_t0", np.zeros(0)), dtype=np.float64),
        bout_t1=np.asarray(intervals.get("bout_t1", np.zeros(0)), dtype=np.float64),
        bout_kind=np.asarray(intervals.get("bout_kind", np.zeros(0)), dtype=np.int8),
        bout_duration_s=np.asarray(intervals.get("bout_duration_s", np.zeros(0)), dtype=np.float32),
    )
    _write_meta(meta_path, {
        "node_id": BOUTS_NODE_ID,
        "cache_key_hex": artifact_key(xdf_path),
        "xdf_path": str(Path(xdf_path).resolve()),
        "xdf_filename": Path(xdf_path).name,
        "params_digest": params_digest,
        "ang_threshold_dps": float(ang_threshold_dps),
        "acc_threshold_g": float(acc_threshold_g),
        "arrays": list(_BOUT_ARRAYS),
        "bout_kind_codes": {"angular": 1, "linear_accel": 2, "still": 3},
    })
    return npz_path


def load_head_motion_bouts(xdf_path: Union[str, Path], *, paths: Optional[AppPaths] = None, root: Optional[Union[str, Path]] = None, params_digest: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Bout table for ``xdf_path``. ``None`` when missing or saved under a different threshold digest."""
    npz_path, meta_path = bouts_paths(xdf_path, paths=paths, root=root)
    if not npz_path.is_file():
        return None
    meta = _read_meta(meta_path)
    if params_digest is not None and str(meta.get("params_digest") or "") != str(params_digest):
        return None
    with np.load(npz_path, allow_pickle=False) as blob:
        if params_digest is not None and _npz_token(blob) != str(params_digest):
            return None
        loaded = {name: np.asarray(blob[name]) for name in _BOUT_ARRAYS if name in blob.files}
    loaded["meta"] = meta
    loaded["bouts_npz"] = str(npz_path)
    return loaded


__all__ = [
    "BOUTS_NODE_ID",
    "SERIES_NODE_ID",
    "artifact_key",
    "load_epoch_record",
    "load_head_motion_bouts",
    "load_head_motion_series",
    "save_head_motion_bouts",
    "save_head_motion_series",
    "series_paths",
]
