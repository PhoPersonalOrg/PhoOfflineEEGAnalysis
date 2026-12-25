"""Load motion, eQuality, and EEG from catalog XDFs and store head-movement scalars.

Threshold-free series and epoch tables are written to
``computation_cache/batch_artifacts/head_motion_series`` so other analyses can
reload them with ``load_head_motion_series``. Bout intervals for the desk-floor
threshold go to ``head_motion_bouts``. Session scalars are ``head_motion_v1``.
"""

from __future__ import annotations

import argparse
import gc
import logging
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from phoofflineeeganalysis.analysis.cross_session.feature_store import SessionFeatureStore
from phoofflineeeganalysis.analysis.cross_session.head_motion import (
    FALLBACK_ACC_G,
    FALLBACK_ANG_DPS,
    bout_intervals,
    desk_epoch_is_still,
    features_from_series,
    noise_floor_thresholds,
    off_head_epoch_medians,
    prepare_motion_series,
    scoring_params_digest,
    series_cache_token,
)
from phoofflineeeganalysis.analysis.cross_session.head_motion_store import load_epoch_record, load_head_motion_series, save_head_motion_bouts, save_head_motion_series
from phoofflineeeganalysis.analysis.cross_session.protocol import DEFAULT_TIMEZONE, HEAD_MOTION_FEATURE_SET

logger = logging.getLogger(__name__)

_CACHE_KEY = "head_motion_v1"
_MOTION_QUAT = ("Q0", "Q1", "Q2", "Q3")
_MOTION_ACC = ("AccX", "AccY", "AccZ")
_MOTION_GYRO = ("GyroX", "GyroY", "GyroZ")
_MIN_DESK_SEC = 20.0


def _json_scalar(value: Any) -> Any:
    if isinstance(value, (bool, np.bool_)):
        return int(bool(value))
    if isinstance(value, (np.integer, int)) and not isinstance(value, bool):
        return int(value)
    if isinstance(value, (np.floating, float)):
        number = float(value)
        return None if not np.isfinite(number) else number
    return value


def _channels(samples: np.ndarray, labels: Sequence[str], names: Sequence[str]) -> Dict[str, np.ndarray]:
    lookup: Dict[str, np.ndarray] = {}
    for index, label in enumerate(labels):
        if index < samples.shape[1]:
            lookup[str(label).lower()] = np.asarray(samples[:, index], dtype=np.float64)
    ## END for index, label in enumerate(labels)...

    found: Dict[str, np.ndarray] = {}
    for name in names:
        column = lookup.get(name.lower())
        if column is not None:
            found[name] = column
    ## END for name in names...

    return found


def _stack(named: Mapping[str, np.ndarray], names: Sequence[str]) -> Optional[np.ndarray]:
    if not all(name in named for name in names):
        return None
    return np.column_stack([named[name] for name in names])


def _sort_time(timestamps: np.ndarray, *arrays: np.ndarray) -> Tuple[np.ndarray, ...]:
    t = np.asarray(timestamps, dtype=np.float64).reshape(-1)
    keep = np.isfinite(t)
    t = t[keep]
    trimmed = []
    for array in arrays:
        arr = np.asarray(array)
        if arr.ndim == 1:
            trimmed.append(arr[keep])
        else:
            trimmed.append(arr[keep])
    ## END for array in arrays...

    order = np.argsort(t, kind="mergesort")
    ordered = [t[order]]
    for arr in trimmed:
        ordered.append(arr[order])
    ## END for arr in trimmed...

    return tuple(ordered)


def _meas_iso(motion_t: np.ndarray, recording_datetime: Any) -> str:
    if motion_t.size and np.isfinite(motion_t[0]) and float(motion_t[0]) > 1.0e9:
        return datetime.fromtimestamp(float(motion_t[0]), tz=timezone.utc).isoformat()
    if recording_datetime is None or (isinstance(recording_datetime, float) and pd.isna(recording_datetime)):
        return ""
    parsed = pd.to_datetime(recording_datetime, utc=True, errors="coerce")
    if pd.isna(parsed):
        return ""
    return parsed.isoformat()


def _sfreq(timestamps: np.ndarray) -> float:
    dt = np.diff(np.asarray(timestamps, dtype=np.float64))
    dt = dt[np.isfinite(dt) & (dt > 0.0)]
    if dt.size == 0:
        return float("nan")
    return float(1.0 / np.median(dt))


def load_recording_arrays(path: Path) -> Dict[str, Any]:
    """EEG (µV), contact quality, and motion arrays for one XDF."""
    from phopymnehelper.epocx_legacy_cq import EEG_1020_CHANNELS
    from phopymnehelper.xdf_load import load_xdf_resilient

    from phoofflineeeganalysis.analysis.cross_session.lateralization import samples_to_microvolts
    from phoofflineeeganalysis.analysis.cross_session.lateralization_extract import _EEG_NAMES, _cq_channels, _pick_stream, _relevant_stream_ids, _stream_matrix

    stream_ids = _relevant_stream_ids(path)
    if not stream_ids:
        raise ValueError(f"{path.name} has no EEG, eQuality, or Motion stream")
    streams, _header = load_xdf_resilient(path, synchronize_clocks=True, handle_clock_resets=True, dejitter_timestamps=False, verbose=False, warn=True, select_streams=stream_ids)
    parsed = []
    for stream in streams:
        row = _stream_matrix(stream)
        if row is not None:
            parsed.append(row)
    ## END for stream in streams...

    del streams
    motion = _pick_stream(parsed, "motion")
    eeg = _pick_stream(parsed, "eeg")
    cq = _pick_stream(parsed, "cq")
    if motion is None:
        raise ValueError(f"{path.name} has no motion stream")
    if eeg is None or cq is None:
        raise ValueError(f"{path.name} is missing EEG or eQuality, so headset-off cannot be scored")
    motion_samples, motion_t, motion_labels, _motion_fs, _motion_name, _motion_type = motion
    motion_named = _channels(motion_samples, motion_labels, _MOTION_QUAT + _MOTION_ACC + _MOTION_GYRO)
    accel = _stack(motion_named, _MOTION_ACC)
    quaternions = _stack(motion_named, _MOTION_QUAT)
    gyro = _stack(motion_named, _MOTION_GYRO)
    if accel is None or (quaternions is None and gyro is None):
        raise ValueError(f"{path.name} motion channels {list(motion_labels)} are not quaternion/accel or accel/gyro")
    if quaternions is not None:
        motion_t, accel, quaternions = _sort_time(motion_t, accel, quaternions)
        gyro = None
    else:
        motion_t, accel, gyro = _sort_time(motion_t, accel, gyro)
    eeg_samples, eeg_t, eeg_labels, _eeg_fs, _eeg_name, _eeg_type = eeg
    eeg_uv, _unit = samples_to_microvolts(np.asarray(eeg_samples, dtype=np.float64))
    eeg_named = _channels(eeg_uv, eeg_labels, _EEG_NAMES)
    if eeg_named:
        eeg_mat = np.column_stack([eeg_named[name] for name in _EEG_NAMES if name in eeg_named])
    else:
        eeg_mat = eeg_uv
    eeg_t, eeg_mat = _sort_time(eeg_t, eeg_mat)
    cq_samples, cq_t, cq_labels, cq_fs, _cq_name, _cq_type = cq
    cq_order = np.argsort(np.asarray(cq_t, dtype=np.float64).reshape(-1), kind="mergesort")
    cq_t = np.asarray(cq_t, dtype=np.float64).reshape(-1)[cq_order]
    cq_samples = np.asarray(cq_samples)[cq_order]
    cq_named, legacy, corrupt = _cq_channels(cq_samples, cq_labels, cq_fs, None)
    cq_cols = []
    for channel in EEG_1020_CHANNELS:
        if channel in cq_named:
            cq_cols.append(np.asarray(cq_named[channel], dtype=np.float64).reshape(-1))
        else:
            cq_cols.append(np.full(cq_t.shape[0], np.nan, dtype=np.float64))
    ## END for channel in EEG_1020_CHANNELS...

    cq_mat = np.column_stack(cq_cols) if cq_cols else np.zeros((cq_t.shape[0], 0), dtype=np.float64)
    if cq_mat.shape[0] != cq_t.shape[0]:
        n = min(cq_mat.shape[0], cq_t.shape[0])
        cq_mat = cq_mat[:n]
        cq_t = cq_t[:n]
    return {
        "motion_t": motion_t,
        "accel": accel,
        "quaternions": quaternions,
        "gyro": gyro,
        "eeg_t": eeg_t,
        "eeg": eeg_mat,
        "cq_t": cq_t,
        "cq": cq_mat,
        "cq_legacy_nibble": int(legacy),
        "cq_broadcast_corrupt": int(corrupt),
    }


def ensure_series_cache(path: Path, recording_datetime: Any, token: str, *, paths: Any = None) -> Dict[str, Any]:
    """Return the epoch record, building the shared series artifact when it is missing or stale."""
    cached = load_epoch_record(path, paths=paths, token=token)
    if cached is not None:
        cached["from_cache"] = 1
        return cached
    loaded = load_recording_arrays(path)
    prepared = prepare_motion_series(
        loaded["motion_t"],
        loaded["accel"],
        quaternions=loaded["quaternions"],
        gyro=loaded["gyro"],
        eeg_t=loaded["eeg_t"],
        eeg=loaded["eeg"],
        cq_t=loaded["cq_t"],
        cq=loaded["cq"],
    )
    meas_date = _meas_iso(prepared["motion_t"], recording_datetime)
    save_head_motion_series(
        path,
        prepared,
        meas_date=meas_date,
        sfreq_hz=_sfreq(prepared["motion_t"]),
        cq_legacy_nibble=int(loaded["cq_legacy_nibble"]),
        cq_broadcast_corrupt=int(loaded["cq_broadcast_corrupt"]),
        paths=paths,
    )
    record = load_epoch_record(path, paths=paths, token=token)
    if record is None:
        raise RuntimeError(f"failed to reload head-motion series for {path.name}")
    record["from_cache"] = 0
    return record


def sessions_in_window(catalog: Any, start_local: date, end_local: date, timezone_name: str = DEFAULT_TIMEZONE) -> List[Tuple[Path, Any]]:
    """On-disk catalog XDFs whose local recording date falls in the window."""
    from phoofflineeeganalysis.analysis.cross_session.selection import sessions_frame_with_local_dates

    frame = sessions_frame_with_local_dates(catalog, timezone_name=timezone_name)
    if frame.empty:
        return []
    mask = frame["local_date"].notna()
    mask &= frame["local_date"] >= start_local.isoformat()
    mask &= frame["local_date"] <= end_local.isoformat()
    chosen: List[Tuple[Path, Any]] = []
    seen = set()
    for _, row in frame.loc[mask].iterrows():
        path = Path(str(row.get("xdf_path") or ""))
        if not path.is_file() or "_synced" in path.name:
            continue
        resolved = path.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        chosen.append((resolved, row.get("recording_datetime")))
    ## END for _, row in frame.loc[mask].iterrows()...

    return chosen


def _existing_paths(store: SessionFeatureStore, digest: str) -> set:
    rows = store.list_rows(feature_set_id=HEAD_MOTION_FEATURE_SET)
    if rows.empty or "params_digest" not in rows.columns:
        return set()
    keep = rows.loc[rows["params_digest"] == digest, "xdf_path"]
    return {str(p) for p in keep.tolist()}


def _desk_epochs(record: Dict[str, Any]) -> Tuple[np.ndarray, np.ndarray, int]:
    off = np.asarray(record["epoch_off"], dtype=bool)
    ang = np.asarray(record["epoch_ang_rms"], dtype=np.float64)
    lin = np.asarray(record["epoch_lin_rms"], dtype=np.float64)
    if np.any(off):
        ang = ang[off]
        lin = lin[off]
    still = int(record["never_worn"]) == 1 and float(record["off_head_sec"]) >= _MIN_DESK_SEC and desk_epoch_is_still(ang, lin)
    return ang, lin, int(still)


def _load_series(path: Path, token: str, *, paths: Any = None) -> Dict[str, Any]:
    loaded = load_head_motion_series(path, paths=paths)
    if loaded is None:
        raise ValueError(f"stale or missing head-motion series for {path.name} (token {token})")
    return loaded


def _scalar_row(record: Dict[str, Any], features: Dict[str, float], thresholds: Dict[str, Any], timezone_name: str) -> Dict[str, Any]:
    from phoofflineeeganalysis.analysis.cross_session.analyses.lateralization_trends import format_clock_12h

    row: Dict[str, Any] = {
        "xdf_filename": record["xdf_filename"] or Path(record["path"]).name,
        "meas_date": record["meas_date"],
        "start_12h": format_clock_12h(record["meas_date"], timezone_name) if record["meas_date"] else "",
        "duration_s": record["duration_s"],
        "sfreq_hz": record["sfreq_hz"],
        "motion_kind": record["motion_kind"],
        "never_worn": record["never_worn"],
        "used_for_noise_floor": record["used_for_noise_floor"],
        "n_epochs": record["n_epochs"],
        "off_head_fraction": record["off_head_fraction"],
        "off_head_sec": record["off_head_sec"],
        "terminal_off_sec": record["terminal_off_sec"],
        "mid_off_sec": record["mid_off_sec"],
        "median_cq": record["median_cq"],
        "median_eeg_std_uv": record["median_eeg_std_uv"],
        "cq_legacy_nibble": record["cq_legacy_nibble"],
        "cq_broadcast_corrupt": record["cq_broadcast_corrupt"],
        "ang_threshold_dps": float(thresholds["ang_threshold_dps"]),
        "acc_threshold_g": float(thresholds["acc_threshold_g"]),
        "ang_floor_p99_dps": float(thresholds.get("ang_floor_p99_dps", thresholds["ang_threshold_dps"])),
        "acc_floor_p99_g": float(thresholds.get("acc_floor_p99_g", thresholds["acc_threshold_g"])),
        "threshold_source": str(thresholds["source"]),
        "threshold_n_epochs": int(thresholds["n_epochs"]),
        "series_npz": str(record.get("series_npz") or ""),
        "bouts_npz": str(record.get("bouts_npz") or ""),
    }
    for key, value in features.items():
        row[key] = value
    ## END for key, value in features.items()...

    return {key: _json_scalar(value) for key, value in row.items()}


def extract_head_motion(sessions: Sequence[Tuple[Path, Any]], store: SessionFeatureStore, *, skip_existing: bool = True, timezone_name: str = DEFAULT_TIMEZONE, paths: Any = None) -> Dict[str, Any]:
    """Cache series, set the desk floor, and upsert ``head_motion_v1``."""
    token = series_cache_token()
    records: List[Dict[str, Any]] = []
    failures: List[Dict[str, str]] = []
    n_cached = 0
    n = len(sessions)
    for index, (path, recording_datetime) in enumerate(sessions, start=1):
        print(f"({index}/{n}) series {path.name}", flush=True)
        try:
            record = ensure_series_cache(path, recording_datetime, token, paths=paths)
        except ValueError as exc:
            logger.warning("%s", exc)
            failures.append({"xdf_path": str(path), "error": str(exc)})
            continue
        except Exception as exc:
            logger.exception("Head-motion series failed for %s", path)
            failures.append({"xdf_path": str(path), "error": f"{type(exc).__name__}: {exc}"})
            gc.collect()
            continue
        if record.get("from_cache"):
            n_cached += 1
        _ang, _lin, used = _desk_epochs(record)
        record["used_for_noise_floor"] = used
        records.append(record)
        gc.collect()
    ## END for index, (path, recording_datetime) in enumerate(sessions, start=1)...

    floor_ang: List[np.ndarray] = []
    floor_lin: List[np.ndarray] = []
    for record in records:
        if not record["used_for_noise_floor"]:
            continue
        series = load_head_motion_series(Path(record["path"]), paths=paths)
        if series is None:
            continue
        floor_ang.append(off_head_epoch_medians(series["motion_t"], series["ang_dps"], series["epoch_t0"], series["epoch_t1"], series["epoch_off"]))
        floor_lin.append(off_head_epoch_medians(series["motion_t"], series["lin_g"], series["epoch_t0"], series["epoch_t1"], series["epoch_off"]))
    ## END for record in records...

    if floor_ang:
        measured = noise_floor_thresholds(np.concatenate(floor_ang), np.concatenate(floor_lin))
    else:
        measured = noise_floor_thresholds(np.zeros(0, dtype=np.float64), np.zeros(0, dtype=np.float64))
    ang_thr = float(measured["ang_threshold_dps"])
    acc_thr = float(measured["acc_threshold_g"])
    source = str(measured["source"])
    if source != "fallback" and (ang_thr < FALLBACK_ANG_DPS or acc_thr < FALLBACK_ACC_G):
        source = "never_worn_median_p99_raised"
        ang_thr = max(ang_thr, FALLBACK_ANG_DPS)
        acc_thr = max(acc_thr, FALLBACK_ACC_G)
    thresholds = {
        "ang_threshold_dps": ang_thr,
        "acc_threshold_g": acc_thr,
        "source": source,
        "n_epochs": int(measured["n_epochs"]),
        "ang_floor_p99_dps": float(measured["ang_threshold_dps"]),
        "acc_floor_p99_g": float(measured["acc_threshold_g"]),
    }
    digest = scoring_params_digest(float(thresholds["ang_threshold_dps"]), float(thresholds["acc_threshold_g"]))
    already = _existing_paths(store, digest) if skip_existing else set()
    scored_paths: List[str] = []
    skipped = 0
    for index, record in enumerate(records, start=1):
        path = Path(record["path"])
        resolved = str(path.resolve())
        if resolved in already:
            skipped += 1
            continue
        print(f"({index}/{len(records)}) features {path.name}", flush=True)
        try:
            series = _load_series(path, token, paths=paths)
            ang_thr = float(thresholds["ang_threshold_dps"])
            acc_thr = float(thresholds["acc_threshold_g"])
            features = features_from_series(series["motion_t"], series["ang_dps"], series["lin_g"], series["worn"], ang_threshold_dps=ang_thr, acc_threshold_g=acc_thr)
            intervals = bout_intervals(series["motion_t"], series["ang_dps"], series["lin_g"], series["worn"], ang_threshold_dps=ang_thr, acc_threshold_g=acc_thr)
            record["bouts_npz"] = str(save_head_motion_bouts(path, intervals, ang_threshold_dps=ang_thr, acc_threshold_g=acc_thr, params_digest=digest, paths=paths))
            row = _scalar_row(record, features, thresholds, timezone_name)
            store.upsert_row(xdf_path=resolved, feature_set_id=HEAD_MOTION_FEATURE_SET, cache_key_hex=_CACHE_KEY, scalars=row, params_digest=digest)
            scored_paths.append(resolved)
        except Exception as exc:
            logger.exception("Head-motion features failed for %s", path)
            failures.append({"xdf_path": resolved, "error": f"{type(exc).__name__}: {exc}"})
        gc.collect()
    ## END for index, record in enumerate(records, start=1)...

    return {
        "n_candidates": n,
        "n_series": len(records),
        "n_series_cached": n_cached,
        "n_scored": len(scored_paths),
        "n_skipped_existing": skipped,
        "n_failed": len(failures),
        "failures": failures,
        "thresholds": thresholds,
        "params_digest": digest,
        "records": records,
    }


def _print_candidates(records: Sequence[Dict[str, Any]], timezone_name: str) -> None:
    from phoofflineeeganalysis.analysis.cross_session.analyses.lateralization_trends import format_clock_12h

    never = [row for row in records if int(row.get("never_worn") or 0) == 1]
    print(f"\nNever-worn candidates: {len(never)}")
    for row in sorted(never, key=lambda item: float(item.get("duration_s") or 0.0)):
        clock = format_clock_12h(row.get("meas_date") or "", timezone_name) if row.get("meas_date") else ""
        ang = np.asarray(row["epoch_ang_rms"], dtype=np.float64)
        off = np.asarray(row["epoch_off"], dtype=bool)
        if np.any(off):
            ang = ang[off]
        median_ang = float(np.nanmedian(ang)) if ang.size else float("nan")
        print(
            f"  {row.get('xdf_filename')}  {row.get('meas_date', '')[:10]} {clock}  "
            f"dur={float(row.get('duration_s') or 0):.0f}s  eeg_std={float(row.get('median_eeg_std_uv') or float('nan')):.2f}  "
            f"cq={float(row.get('median_cq') or float('nan')):.2f}  ang_med={median_ang:.3f} deg/s  "
            f"floor={'yes' if row.get('used_for_noise_floor') else 'no'}"
        )
    ## END for row in sorted(never, key=lambda item: float(item.get('duration_s') or 0.0))...

    suffixes = [row for row in records if float(row.get("terminal_off_sec") or 0.0) >= 2.0 and int(row.get("never_worn") or 0) == 0]
    print(f"\nTerminal headset-off suffixes: {len(suffixes)}")
    for row in suffixes:
        clock = format_clock_12h(row.get("meas_date") or "", timezone_name) if row.get("meas_date") else ""
        print(f"  {row.get('xdf_filename')}  {clock}  terminal_off={float(row['terminal_off_sec']):.0f}s  worn={float(row['worn_sec']):.0f}s")
    ## END for row in suffixes...


def main(argv: Optional[Sequence[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Extract head-movement features and run the Aug-Dec trend tables")
    parser.add_argument("--start", default="2026-08-17", help="First local day YYYY-MM-DD")
    parser.add_argument("--end", default="2026-12-17", help="Last local day YYYY-MM-DD")
    parser.add_argument("--timezone", default=DEFAULT_TIMEZONE)
    parser.add_argument("--recompute", action="store_true", help="Rewrite feature rows even when the threshold digest matches")
    args = parser.parse_args(argv)
    start_local = date.fromisoformat(args.start)
    end_local = date.fromisoformat(args.end)
    from phoofflineeeganalysis.offline_data_manager.service import OfflineDataManagerService

    service = OfflineDataManagerService()
    store = SessionFeatureStore(paths=service.paths)
    sessions = sessions_in_window(service.session_catalog, start_local, end_local, args.timezone)
    print(f"On-disk sessions {start_local.isoformat()}..{end_local.isoformat()}: {len(sessions)}", flush=True)
    summary = extract_head_motion(sessions, store, skip_existing=not bool(args.recompute), timezone_name=args.timezone, paths=service.paths)
    thresholds = summary["thresholds"]
    print(
        f"series={summary['n_series']} cached={summary['n_series_cached']} scored={summary['n_scored']} "
        f"skipped_existing={summary['n_skipped_existing']} failed={summary['n_failed']}"
    )
    print(
        f"movement floor source={thresholds['source']} n_epochs={thresholds['n_epochs']} "
        f"bout ang={float(thresholds['ang_threshold_dps']):.4g} deg/s  acc={float(thresholds['acc_threshold_g']):.4g} g "
        f"measured median-p99 ang={float(thresholds.get('ang_floor_p99_dps', float('nan'))):.4g} deg/s  "
        f"acc={float(thresholds.get('acc_floor_p99_g', float('nan'))):.4g} g"
    )
    _print_candidates(summary["records"], args.timezone)
    for failure in summary["failures"]:
        print(f"FAILED {failure['xdf_path']}: {failure['error']}")
    ## END for failure in summary["failures"]...

    if not summary["records"]:
        print("No sessions were scored.")
        return 1
    from phoofflineeeganalysis.analysis.cross_session.cohort_runner import CohortRunner

    runner = CohortRunner(service=service, feature_store=store)
    cohort = runner.ensure_and_run(
        "head_motion_trends",
        params={"start_local": start_local, "end_local": end_local, "timezone": args.timezone, "days": None},
        export_pngs=True,
        export_html=False,
        skip_ensure=True,
    )
    result = cohort["result"]
    print(f"trend_sessions={result.meta.get('n_sessions')} worn={result.meta.get('n_worn')} never_worn={result.meta.get('n_never_worn')} gyro_excluded={result.meta.get('n_gyro_excluded')}")
    print(f"output={cohort.get('output_dir')}")
    print(result.meta.get("caveat", ""))
    trends = result.tables.get("trends", pd.DataFrame())
    within = result.tables.get("within_session", pd.DataFrame())
    associations = result.tables.get("eeg_associations", pd.DataFrame())
    if not trends.empty:
        show = trends.loc[trends["reading"] != "not significant"] if "reading" in trends.columns else trends
        print("\nTrends (too few / increases / decreases):")
        print(show.to_string(index=False))
    if within is not None and not within.empty:
        print("\nWithin session:")
        print(within.to_string(index=False))
    if associations is not None and not associations.empty:
        show_assoc = associations.loc[associations["reading"] != "not significant"] if "reading" in associations.columns else associations
        if not show_assoc.empty:
            print("\nEEG summary associations (not a tiredness label):")
            print(show_assoc.to_string(index=False))
    return 0 if summary["n_series"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
