"""Load EEG + eQuality from catalog XDF sessions and store homologous-pair laterality."""

from __future__ import annotations

import gc
import logging
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from phoofflineeeganalysis.analysis.cross_session.feature_store import SessionFeatureStore
from phoofflineeeganalysis.analysis.cross_session.lateralization import score_homologous_pairs, scoring_params_digest, step_hold_align
from phoofflineeeganalysis.analysis.cross_session.protocol import LATERALIZATION_FEATURE_SET
from phoofflineeeganalysis.offline_data_manager.session_catalog import SessionCatalog, inspect_xdf_stream_chips

logger = logging.getLogger(__name__)

_CACHE_KEY = "lateralization_v1"
_EEG_NAMES = ("AF3", "F7", "F3", "FC5", "T7", "P7", "O1", "O2", "P8", "T8", "FC6", "F4", "F8", "AF4")


def _unwrap(value: Any) -> str:
    if isinstance(value, (list, tuple, np.ndarray)):
        if len(value) == 0:
            return ""
        return _unwrap(value[0])
    if value is None:
        return ""
    return str(value)


def _sfreq_hz(info: Mapping[str, Any], timestamps: np.ndarray) -> float:
    try:
        nominal = float(_unwrap(info.get("nominal_srate")))
    except ValueError:
        nominal = 0.0
    if nominal >= 1.0:
        return nominal
    dt = np.diff(np.asarray(timestamps, dtype=np.float64))
    dt = dt[np.isfinite(dt) & (dt > 0.0)]
    if dt.size == 0:
        return 128.0
    return float(1.0 / np.median(dt))


def _stream_matrix(stream: Mapping[str, Any]) -> Optional[Tuple[np.ndarray, np.ndarray, List[str], float, str, str]]:
    """Return ``(samples[n, ch], timestamps, labels, sfreq, name, type)`` or None."""
    from phopymnehelper.xdf_files import LabRecorderXDF

    info = stream.get("info") or {}
    if not isinstance(info, dict):
        return None
    name = _unwrap(info.get("name"))
    stream_type = _unwrap(info.get("type"))
    timestamps = np.asarray(stream.get("time_stamps"), dtype=np.float64).reshape(-1)
    try:
        samples = np.asarray(stream.get("time_series"), dtype=np.float64)
    except (TypeError, ValueError):
        return None
    if samples.ndim == 1:
        samples = samples.reshape(-1, 1)
    if samples.ndim != 2 or samples.shape[0] == 0 or timestamps.shape[0] != samples.shape[0]:
        return None
    labels = LabRecorderXDF.extract_channel_labels_from_stream_info(info, stream_type, name, int(samples.shape[1]))
    if len(labels) != int(samples.shape[1]):
        labels = [f"Channel_{i}" for i in range(int(samples.shape[1]))]
    return samples, timestamps, list(labels), _sfreq_hz(info, timestamps), name, stream_type


def _pick_stream(parsed: Sequence[Tuple[np.ndarray, np.ndarray, List[str], float, str, str]], kind: str) -> Optional[Tuple[np.ndarray, np.ndarray, List[str], float, str, str]]:
    from phopymnehelper.xdf_files import LabRecorderXDF

    if kind == "eeg":
        matches = [row for row in parsed if LabRecorderXDF._is_eeg_stream(row[5], row[4])]
        preferred = [row for row in matches if row[4] == "Epoc X"]
    elif kind == "cq":
        matches = [row for row in parsed if LabRecorderXDF._is_eeg_quality_stream(row[5], row[4])]
        preferred = [row for row in matches if "equality" in row[4].lower() or row[5].upper() == "CQ"]
    elif kind == "motion":
        matches = [row for row in parsed if LabRecorderXDF._is_motion_stream(row[5], row[4])]
        preferred = [row for row in matches if "motion" in row[4].lower()]
    else:
        raise ValueError(f"unknown stream kind {kind}")
    pool = preferred or matches
    if not pool:
        return None
    return max(pool, key=lambda row: int(row[0].shape[0]))


def _named_channels(samples: np.ndarray, labels: Sequence[str], keep: Sequence[str]) -> Dict[str, np.ndarray]:
    wanted = set(keep)
    out: Dict[str, np.ndarray] = {}
    for idx, label in enumerate(labels):
        if label in wanted and idx < samples.shape[1]:
            out[str(label)] = np.asarray(samples[:, idx], dtype=np.float64)
    ## END for idx, label in enumerate(labels)...

    return out


def _cq_channels(samples: np.ndarray, labels: Sequence[str], sfreq: float, eeg_samples: Optional[np.ndarray]) -> Tuple[Dict[str, np.ndarray], bool, bool]:
    from phopymnehelper.epocx_legacy_cq import EEG_1020_CHANNELS, reconstruct_legacy_equality_array

    eeg_arg = eeg_samples if eeg_samples is not None and eeg_samples.ndim == 2 and eeg_samples.shape[0] == samples.shape[0] else None
    recovered = reconstruct_legacy_equality_array(samples, sfreq=sfreq, eeg_samples=eeg_arg)
    if recovered.was_legacy_nibble or recovered.was_corrupted_broadcast:
        named = {ch: np.asarray(recovered.cq_scores[:, i], dtype=np.float64) for i, ch in enumerate(EEG_1020_CHANNELS)}
    else:
        named = _named_channels(recovered.cq_scores, labels, EEG_1020_CHANNELS)
    return named, bool(recovered.was_legacy_nibble), bool(recovered.was_corrupted_broadcast)


def _motion_bad_mask(eeg_t: np.ndarray, samples: np.ndarray, labels: Sequence[str], timestamps: np.ndarray) -> Optional[np.ndarray]:
    from phopymnehelper.motion_data import MotionData

    named = _named_channels(samples, labels, ("AccX", "AccY", "AccZ"))
    if not all(ch in named for ch in ("AccX", "AccY", "AccZ")):
        return None
    motion_df = pd.DataFrame({"t": np.asarray(timestamps, dtype=np.float64), "AccX": named["AccX"], "AccY": named["AccY"], "AccZ": named["AccZ"]})
    _annotations, intervals = MotionData.find_high_accel_periods(motion_df, total_accel_threshold=0.5, should_set_bad_period_annotations=False, minimum_bad_duration=0.05)
    mask = np.zeros(eeg_t.shape[0], dtype=bool)
    if intervals is None or len(intervals) == 0 or "onset" not in intervals.columns or "duration" not in intervals.columns:
        return mask
    onsets = pd.to_numeric(intervals["onset"], errors="coerce").to_numpy(dtype=np.float64)
    durations = intervals["duration"]
    if pd.api.types.is_timedelta64_dtype(durations.dtype):
        dur_s = durations.dt.total_seconds().to_numpy(dtype=np.float64)
    else:
        dur_s = pd.to_numeric(durations, errors="coerce").to_numpy(dtype=np.float64)
    t = np.asarray(eeg_t, dtype=np.float64)
    for onset, dur in zip(onsets, dur_s):
        if not np.isfinite(onset) or not np.isfinite(dur) or dur <= 0.0:
            continue
        i0 = int(np.searchsorted(t, float(onset), side="left"))
        i1 = int(np.searchsorted(t, float(onset) + float(dur), side="right"))
        if i1 > i0:
            mask[i0:i1] = True
    ## END for onset, dur in zip(onsets, dur_s)...

    return mask


def _meas_date_iso(eeg_t: np.ndarray, recording_datetime: Any) -> Optional[str]:
    if eeg_t.size and np.isfinite(eeg_t[0]) and float(eeg_t[0]) > 1.0e9:
        return datetime.fromtimestamp(float(eeg_t[0]), tz=timezone.utc).isoformat()
    if recording_datetime is None or (isinstance(recording_datetime, float) and pd.isna(recording_datetime)):
        return None
    parsed = pd.to_datetime(recording_datetime, utc=True, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.isoformat()


def _relevant_stream_ids(path: Path) -> List[int]:
    import pyxdf
    from phopymnehelper.xdf_files import LabRecorderXDF

    ids: List[int] = []
    for info in pyxdf.resolve_streams(str(path)) or []:
        if not isinstance(info, dict):
            continue
        name = str(info.get("name") or "")
        stream_type = str(info.get("type") or "")
        stream_id = info.get("stream_id")
        if stream_id is None:
            continue
        if LabRecorderXDF._is_eeg_stream(stream_type, name) or LabRecorderXDF._is_eeg_quality_stream(stream_type, name) or LabRecorderXDF._is_motion_stream(stream_type, name):
            ids.append(int(stream_id))
    ## END for info in pyxdf.resolve_streams(str(path)) or []...

    return ids


def score_xdf_recording(path: Path, *, recording_datetime: Any = None) -> Dict[str, Any]:
    """Score one XDF. Requires an EEG stream and an eQuality stream."""
    from phopymnehelper.xdf_load import load_xdf_resilient

    stream_ids = _relevant_stream_ids(path)
    if not stream_ids:
        raise ValueError(f"{path.name} is missing EEG or eQuality")
    streams, _header = load_xdf_resilient(path, synchronize_clocks=True, handle_clock_resets=True, dejitter_timestamps=False, verbose=False, warn=True, select_streams=stream_ids)
    parsed = []
    for stream in streams:
        row = _stream_matrix(stream)
        if row is not None:
            parsed.append(row)
    ## END for stream in streams...

    eeg = _pick_stream(parsed, "eeg")
    cq = _pick_stream(parsed, "cq")
    if eeg is None or cq is None:
        raise ValueError(f"{path.name} is missing EEG or eQuality")
    eeg_samples, eeg_t, eeg_labels, eeg_fs, _eeg_name, _eeg_type = eeg
    cq_samples, cq_t, cq_labels, cq_fs, _cq_name, _cq_type = cq
    cq_named, legacy, corrupt = _cq_channels(cq_samples, cq_labels, cq_fs, eeg_samples)
    order = np.argsort(eeg_t, kind="mergesort")
    eeg_t = eeg_t[order]
    eeg_samples = eeg_samples[order]
    eeg_named = _named_channels(eeg_samples, eeg_labels, _EEG_NAMES)
    if not eeg_named:
        raise ValueError(f"{path.name} EEG stream has none of the EPOC X channel names")
    aligned_cq: Dict[str, np.ndarray] = {}
    for ch, series in cq_named.items():
        if ch not in eeg_named:
            continue
        aligned_cq[ch] = np.asarray(step_hold_align(cq_t, series, eeg_t), dtype=np.float64).reshape(-1)
    ## END for ch, series in cq_named.items()...

    motion = _pick_stream(parsed, "motion")
    motion_mask = None
    motion_gate = 0
    if motion is not None:
        try:
            motion_mask = _motion_bad_mask(eeg_t, motion[0], motion[2], motion[1])
            motion_gate = 1 if motion_mask is not None else 0
        except Exception:
            logger.warning("Motion gate skipped for %s\n%s", path.name, traceback.format_exc())
            motion_mask = None
            motion_gate = 0
    scored = score_homologous_pairs(eeg_named, aligned_cq, eeg_fs, motion_bad=motion_mask)
    unit = str(scored.pop("eeg_unit", ""))
    duration_s = float(eeg_t[-1] - eeg_t[0]) if eeg_t.size >= 2 else 0.0
    row: Dict[str, Any] = {
        "xdf_filename": path.name,
        "xdf_path": str(path.resolve()),
        "meas_date": _meas_date_iso(eeg_t, recording_datetime),
        "duration_s": duration_s,
        "sfreq_hz": float(eeg_fs),
        "n_channels": int(len(eeg_named)),
        "motion_gate": int(motion_gate),
        "cq_legacy_nibble": int(legacy),
        "cq_broadcast_corrupt": int(corrupt),
        "eeg_unit": unit,
    }
    row.update(scored)
    return row


def catalog_eeg_cq_paths(catalog: SessionCatalog, *, inspect_missing_streams: bool = True) -> List[Tuple[Path, Any]]:
    """Non-discovered catalog sessions whose stream chips include EEG and CQ, and whose file exists."""
    frame = catalog.load_sessions_dataframe()
    if frame.empty:
        return []
    chosen: List[Tuple[Path, Any]] = []
    for _, session in frame.iterrows():
        status = str(session.get("status") or "")
        if status == "discovered":
            continue
        path = Path(str(session.get("xdf_path") or ""))
        if not path.is_file():
            continue
        streams = [str(s) for s in (session.get("streams") or [])]
        if "EEG" not in streams or "CQ" not in streams:
            if not inspect_missing_streams:
                continue
            streams = inspect_xdf_stream_chips(path)
            if "EEG" not in streams or "CQ" not in streams:
                continue
        chosen.append((path.resolve(), session.get("recording_datetime")))
    ## END for _, session in frame.iterrows()...

    return chosen


def _existing_param_paths(store: SessionFeatureStore) -> set:
    rows = store.list_rows(feature_set_id=LATERALIZATION_FEATURE_SET)
    if rows.empty or "params_digest" not in rows.columns:
        return set()
    digest = scoring_params_digest()
    keep = rows.loc[rows["params_digest"] == digest, "xdf_path"]
    return {str(p) for p in keep.tolist()}


def extract_lateralization_sessions(sessions: Sequence[Tuple[Path, Any]], store: SessionFeatureStore, *, skip_existing: bool = True) -> Dict[str, Any]:
    """Score sessions and upsert ``lateralization_v1``. Returns counts and failure rows."""
    digest = scoring_params_digest()
    already = _existing_param_paths(store) if skip_existing else set()
    scored_paths: List[str] = []
    skipped = 0
    failures: List[Dict[str, str]] = []
    n = len(sessions)
    for index, (path, recording_datetime) in enumerate(sessions, start=1):
        resolved = str(Path(path).resolve())
        if resolved in already:
            skipped += 1
            logger.info("(%s/%s) skip existing %s", index, n, Path(path).name)
            continue
        logger.info("(%s/%s) scoring %s", index, n, Path(path).name)
        try:
            row = score_xdf_recording(Path(path), recording_datetime=recording_datetime)
            store.upsert_row(xdf_path=resolved, feature_set_id=LATERALIZATION_FEATURE_SET, cache_key_hex=_CACHE_KEY, scalars=row, params_digest=digest)
            scored_paths.append(resolved)
        except Exception as exc:
            logger.exception("Lateralization extract failed for %s", path)
            failures.append({"xdf_path": resolved, "error": f"{type(exc).__name__}: {exc}"})
        gc.collect()
    ## END for index, (path, recording_datetime) in enumerate(sessions, start=1)...

    return {
        "n_candidates": n,
        "n_scored": len(scored_paths),
        "n_skipped_existing": skipped,
        "n_failed": len(failures),
        "failures": failures,
        "scored_paths": scored_paths,
        "params_digest": digest,
    }


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    from phoofflineeeganalysis.offline_data_manager.service import OfflineDataManagerService

    service = OfflineDataManagerService()
    store = SessionFeatureStore(paths=service.paths)
    sessions = catalog_eeg_cq_paths(service.session_catalog)
    logger.info("Catalog sessions with EEG and eQuality (excluding discovered): %s", len(sessions))
    summary = extract_lateralization_sessions(sessions, store, skip_existing=True)
    print(
        f"candidates={summary['n_candidates']} scored={summary['n_scored']} "
        f"skipped_existing={summary['n_skipped_existing']} failed={summary['n_failed']}"
    )
    for failure in summary["failures"]:
        print(f"FAILED {failure['xdf_path']}: {failure['error']}")
    ## END for failure in summary["failures"]...

    if not sessions:
        print("No catalog sessions with both EEG and eQuality.")
        return 0
    from phoofflineeeganalysis.analysis.cross_session.cohort_runner import CohortRunner

    runner = CohortRunner(service=service, feature_store=store)
    cohort = runner.ensure_and_run("lateralization_trends", params={"xdf_paths": [path for path, _when in sessions], "days": None, "timezone": "America/Los_Angeles"}, export_pngs=True, export_html=False, skip_ensure=True)
    result = cohort["result"]
    coverage = result.tables.get("coverage", pd.DataFrame())
    trends = result.tables.get("trends", pd.DataFrame())
    print(f"trend_sessions={result.meta.get('n_sessions')} output={cohort.get('output_dir')}")
    if result.meta.get("occipital_note"):
        print(result.meta["occipital_note"])
    print(result.meta.get("caveat", ""))
    if not coverage.empty:
        print(coverage.to_string(index=False))
    if not trends.empty:
        show = trends.loc[trends["reading"].isin(["survives CQ control", "raw only (lost after CQ control)", "coverage tracks time"])]
        alpha = show.loc[show["band"] == "alpha"] if "band" in show.columns else show
        print("Notable alpha trends:")
        if alpha.empty:
            print("none")
        else:
            cols = [c for c in ("series", "pair", "n", "slope_raw", "p_raw", "slope_controlled", "p_controlled", "reading") if c in alpha.columns]
            print(alpha[cols].to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
