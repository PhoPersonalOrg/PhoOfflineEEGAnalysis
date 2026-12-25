"""Standard behavior interval schema + mask/run/hysteresis helpers shared by all detectors."""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from phoofflineeeganalysis.behavior_video.timeutils import unix_to_utc

INTERVAL_COLUMNS: List[str] = ["start_unix", "end_unix", "start_utc", "end_utc", "duration_s", "label", "detector_id", "confidence", "video_path", "meta_json"]
TIMESERIES_COLUMNS: List[str] = ["t_unix", "detector_id", "series", "value"]


def empty_intervals_df() -> pd.DataFrame:
    df = pd.DataFrame({c: pd.Series(dtype="float64") for c in ("start_unix", "end_unix", "duration_s", "confidence")})
    df["start_utc"] = pd.Series(dtype="datetime64[ns, UTC]")
    df["end_utc"] = pd.Series(dtype="datetime64[ns, UTC]")
    for c in ("label", "detector_id", "video_path", "meta_json"):
        df[c] = pd.Series(dtype="object")
    return df[INTERVAL_COLUMNS]


def empty_timeseries_df() -> pd.DataFrame:
    return pd.DataFrame({"t_unix": pd.Series(dtype="float64"), "detector_id": pd.Series(dtype="object"), "series": pd.Series(dtype="object"), "value": pd.Series(dtype="float64")})


def make_intervals_df(records: Iterable[Mapping[str, Any]], detector_id: str) -> pd.DataFrame:
    """Build a schema-conformant intervals DataFrame from dicts with at least ``start_unix``, ``end_unix``, ``label``."""
    rows = []
    for rec in records:
        meta = {k: (None if isinstance(v, float) and not np.isfinite(v) else v) for k, v in (rec.get("meta") or {}).items()}
        rows.append({"start_unix": float(rec["start_unix"]), "end_unix": float(rec["end_unix"]), "label": str(rec["label"]), "detector_id": detector_id, "confidence": float(rec.get("confidence", np.nan)) if rec.get("confidence") is not None else np.nan, "video_path": rec.get("video_path"), "meta_json": json.dumps(meta, default=_json_default, sort_keys=True)})
    ## END for rec in records...

    if not rows:
        return empty_intervals_df()
    df = pd.DataFrame(rows)
    df["duration_s"] = df["end_unix"] - df["start_unix"]
    df["start_utc"] = pd.Series(unix_to_utc(df["start_unix"])).set_axis(df.index)
    df["end_utc"] = pd.Series(unix_to_utc(df["end_unix"])).set_axis(df.index)
    return df[INTERVAL_COLUMNS].sort_values("start_unix", kind="stable").reset_index(drop=True)


def make_timeseries_df(t_unix: Sequence[float], series: Mapping[str, Sequence[float]], detector_id: str) -> pd.DataFrame:
    """Long-format timeseries: one row per (t, series)."""
    t = np.asarray(t_unix, dtype=float)
    if t.size == 0 or not series:
        return empty_timeseries_df()
    parts = [pd.DataFrame({"t_unix": t, "detector_id": detector_id, "series": name, "value": np.asarray(vals, dtype=float)}) for name, vals in series.items()]
    return pd.concat(parts, ignore_index=True)


def _json_default(obj: Any) -> Any:
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        return None if np.isnan(obj) else float(obj)
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    return str(obj)


def median_dt(t: np.ndarray, default: float = 0.25) -> float:
    if t.size < 2:
        return default
    d = np.diff(t)
    d = d[d > 0]
    return float(np.median(d)) if d.size else default


def runs_of_true(mask: np.ndarray) -> List[Tuple[int, int]]:
    """Inclusive ``(i_start, i_end)`` index runs where *mask* is True."""
    m = np.asarray(mask, dtype=bool)
    if m.size == 0:
        return []
    padded = np.concatenate([[False], m, [False]])
    diff = np.diff(padded.astype(np.int8))
    starts = np.where(diff == 1)[0]
    ends = np.where(diff == -1)[0] - 1
    return list(zip(starts.tolist(), ends.tolist()))


def mask_to_intervals(t: np.ndarray, mask: np.ndarray, max_gap_s: float = 5.0, merge_gap_s: float = 0.0, min_duration_s: float = 0.0, max_duration_s: Optional[float] = None) -> List[Tuple[float, float, int, int]]:
    """Convert a per-sample boolean mask into ``(start_t, end_t, i_start, i_end)`` intervals.

    - runs break where consecutive sample times differ by more than ``max_gap_s`` (no video coverage)
    - each run spans ``[t[i0] - dt/2, t[i1] + dt/2]``
    - runs separated by <= ``merge_gap_s`` are merged (never across a coverage gap)
    - runs shorter than ``min_duration_s`` (or longer than ``max_duration_s``) are dropped
    """
    t = np.asarray(t, dtype=float)
    m = np.asarray(mask, dtype=bool)
    if t.size == 0:
        return []
    dt = median_dt(t)
    gap_break = np.concatenate([[False], np.diff(t) > max_gap_s])
    raw: List[List[float]] = []
    for i0, i1 in runs_of_true(m):
        seg_start = i0
        for j in range(i0 + 1, i1 + 1):
            if gap_break[j]:
                raw.append([seg_start, j - 1])
                seg_start = j
        ## END for j in range(i0 + 1, i1 + 1)...

        raw.append([seg_start, i1])
    ## END for i0, i1 in runs_of_true(m)...

    merged: List[List[float]] = []
    for i0, i1 in raw:
        if merged:
            p0, p1 = merged[-1]
            gap = (t[i0] - dt / 2) - (t[p1] + dt / 2)
            crosses_gap = bool(gap_break[p1 + 1:i0 + 1].any())
            if gap <= merge_gap_s and not crosses_gap:
                merged[-1][1] = i1
                continue
        merged.append([i0, i1])
    ## END for i0, i1 in raw...

    out: List[Tuple[float, float, int, int]] = []
    for i0, i1 in merged:
        start, end = float(t[int(i0)] - dt / 2), float(t[int(i1)] + dt / 2)
        dur = end - start
        if dur < min_duration_s:
            continue
        if max_duration_s is not None and dur > max_duration_s:
            continue
        out.append((start, end, int(i0), int(i1)))
    ## END for i0, i1 in merged...

    return out


def coverage_mask_intervals(t: np.ndarray, max_gap_s: float = 5.0) -> List[Tuple[float, float, int, int]]:
    return mask_to_intervals(t, np.ones(np.asarray(t).shape[0], dtype=bool), max_gap_s=max_gap_s)


def hysteresis(score: np.ndarray, on_threshold: float, off_threshold: float, initial: bool = False) -> np.ndarray:
    """Schmitt-trigger thresholding; NaN scores hold the previous state."""
    s = np.asarray(score, dtype=float)
    out = np.zeros(s.shape[0], dtype=bool)
    state = bool(initial)
    for i, v in enumerate(s):
        if not np.isnan(v):
            if state and v < off_threshold:
                state = False
            elif not state and v >= on_threshold:
                state = True
        out[i] = state
    ## END for i, v in enumerate(s)...

    return out


def rolling_mean_time(t: np.ndarray, values: np.ndarray, window_s: float, center: bool = True, min_periods: int = 1) -> np.ndarray:
    """Rolling mean over a time window (in samples estimated from the median sample period)."""
    v = pd.Series(np.asarray(values, dtype=float))
    if window_s <= 0 or v.size == 0:
        return v.to_numpy()
    n = max(1, int(round(window_s / median_dt(np.asarray(t, dtype=float)))))
    return v.rolling(n, center=center, min_periods=min_periods).mean().to_numpy()


def rolling_min_time(t: np.ndarray, values: np.ndarray, window_s: float, center: bool = True, min_periods: int = 1) -> np.ndarray:
    v = pd.Series(np.asarray(values, dtype=float))
    if window_s <= 0 or v.size == 0:
        return v.to_numpy()
    n = max(1, int(round(window_s / median_dt(np.asarray(t, dtype=float)))))
    return v.rolling(n, center=center, min_periods=min_periods).min().to_numpy()


def bin_times(t: np.ndarray, bin_s: float, origin: Optional[float] = None) -> np.ndarray:
    """Bin index per sample (bins of ``bin_s`` seconds from *origin*, default floor of first t)."""
    t = np.asarray(t, dtype=float)
    if t.size == 0:
        return np.zeros(0, dtype=np.int64)
    o = float(np.floor(t[0] / bin_s) * bin_s) if origin is None else float(origin)
    return np.floor((t - o) / bin_s).astype(np.int64)


def video_path_at(features: pd.DataFrame, t_value: float) -> Optional[str]:
    if "video_path" not in features.columns or features.empty:
        return None
    idx = int(np.clip(np.searchsorted(features["t_unix"].to_numpy(), t_value), 0, len(features) - 1))
    return str(features["video_path"].iloc[idx])


def col(features: pd.DataFrame, name: str, default: float = np.nan) -> np.ndarray:
    """Column as float array, or a constant array when missing."""
    if name in features.columns:
        return pd.to_numeric(features[name], errors="coerce").to_numpy(dtype=float)
    return np.full(len(features), default, dtype=float)


__all__ = ["INTERVAL_COLUMNS", "TIMESERIES_COLUMNS", "empty_intervals_df", "empty_timeseries_df", "make_intervals_df", "make_timeseries_df", "median_dt", "runs_of_true", "mask_to_intervals", "coverage_mask_intervals", "hysteresis", "rolling_mean_time", "rolling_min_time", "bin_times", "video_path_at", "col"]
