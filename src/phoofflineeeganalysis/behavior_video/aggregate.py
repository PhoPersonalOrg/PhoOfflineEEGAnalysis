"""Day-level stitching of per-clip features and day summaries."""

from __future__ import annotations

from typing import Any, Dict, Optional, Sequence, Tuple

import numpy as np
import pandas as pd


def stitch_features(parts: Sequence[Tuple[str, pd.DataFrame]], start_unix: Optional[float] = None, end_unix: Optional[float] = None) -> pd.DataFrame:
    """Concatenate per-video feature tables into one time-sorted table.

    Adds ``video_path``; overlapping samples between consecutive clips keep the earlier clip's rows.
    The result has a positional index (detectors index samples by position).
    """
    frames = []
    ext_ids: list = []
    for video_path, df in parts:
        if df is None or df.empty:
            continue
        d = df.copy()
        d["video_path"] = str(video_path)
        frames.append(d)
        for eid in df.attrs.get("extractor_ids", []):
            if eid not in ext_ids:
                ext_ids.append(eid)
        ## END for eid in df.attrs.get("extractor_ids", [])...

    ## END for video_path, df in parts...

    if not frames:
        out = pd.DataFrame({"t_unix": pd.Series(dtype="float64"), "video_path": pd.Series(dtype="object")})
        out.attrs["extractor_ids"] = ext_ids
        return out
    frames = sorted(frames, key=lambda d: float(d["t_unix"].iloc[0]))
    kept = [frames[0]]
    last_end = float(frames[0]["t_unix"].iloc[-1])
    for d in frames[1:]:
        d = d.loc[d["t_unix"] > last_end]
        if not d.empty:
            kept.append(d)
            last_end = float(d["t_unix"].iloc[-1])
    ## END for d in frames[1:]...

    out = pd.concat(kept, ignore_index=True, sort=False)
    if start_unix is not None:
        out = out.loc[out["t_unix"] >= float(start_unix)]
    if end_unix is not None:
        out = out.loc[out["t_unix"] < float(end_unix)]
    out = out.sort_values("t_unix", kind="stable").reset_index(drop=True)
    out.attrs["extractor_ids"] = ext_ids
    return out


def clip_intervals(intervals: pd.DataFrame, start_unix: float, end_unix: float) -> pd.DataFrame:
    if intervals is None or intervals.empty:
        return intervals
    df = intervals.copy()
    df["start_unix"] = df["start_unix"].clip(lower=start_unix, upper=end_unix)
    df["end_unix"] = df["end_unix"].clip(lower=start_unix, upper=end_unix)
    df = df.loc[df["end_unix"] > df["start_unix"]].copy()
    df["duration_s"] = df["end_unix"] - df["start_unix"]
    df["start_utc"] = pd.to_datetime(df["start_unix"] * 1e9, utc=True)
    df["end_utc"] = pd.to_datetime(df["end_unix"] * 1e9, utc=True)
    return df.reset_index(drop=True)


def pivot_timeseries(timeseries: pd.DataFrame, detector_id: Optional[str] = None) -> pd.DataFrame:
    """Long -> wide (``t_unix`` + one column per ``<detector_id>.<series>``)."""
    if timeseries is None or timeseries.empty:
        return pd.DataFrame({"t_unix": pd.Series(dtype="float64")})
    ts = timeseries if detector_id is None else timeseries.loc[timeseries["detector_id"] == detector_id]
    key = ts["detector_id"].astype(str) + "." + ts["series"].astype(str)
    wide = ts.assign(key=key).pivot_table(index="t_unix", columns="key", values="value", aggfunc="mean").reset_index()
    wide.columns.name = None
    return wide.sort_values("t_unix").reset_index(drop=True)


def summarize_day(intervals: pd.DataFrame, timeseries: pd.DataFrame, n_samples: int = 0, coverage_s: float = 0.0) -> Dict[str, Any]:
    """JSON-friendly day summary (totals per label, event counts, movement stats)."""
    summary: Dict[str, Any] = {"n_samples": int(n_samples), "coverage_s": float(coverage_s)}
    if intervals is not None and not intervals.empty:
        by_label = intervals.groupby("label")["duration_s"].agg(["count", "sum"])
        summary["label_counts"] = {str(k): int(v) for k, v in by_label["count"].items()}
        summary["label_total_s"] = {str(k): float(v) for k, v in by_label["sum"].items()}
    else:
        summary["label_counts"] = {}
        summary["label_total_s"] = {}
    present_s = summary["label_total_s"].get("present", 0.0)
    away_s = summary["label_total_s"].get("away", 0.0)
    summary["present_frac"] = float(present_s / (present_s + away_s)) if (present_s + away_s) > 0 else None
    if timeseries is not None and not timeseries.empty:
        mm = timeseries.loc[(timeseries["detector_id"] == "movement") & (timeseries["series"] == "motion_mean"), "value"]
        summary["motion_mean"] = float(np.nanmean(mm)) if len(mm) and np.isfinite(mm).any() else None
    return summary


__all__ = ["stitch_features", "clip_intervals", "pivot_timeseries", "summarize_day"]
