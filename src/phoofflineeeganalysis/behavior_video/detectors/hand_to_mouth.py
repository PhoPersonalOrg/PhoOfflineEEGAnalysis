"""Hand-to-mouth gestures: hand (MediaPipe fingertips or YOLO-pose wrists) approaching the mouth and leaving again."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Tuple

import numpy as np
import pandas as pd

from phoofflineeeganalysis.behavior_video.detectors.base import BehaviorDetector, DetectorOutput, register_detector
from phoofflineeeganalysis.behavior_video.intervals import bin_times, col, hysteresis, make_intervals_df, make_timeseries_df, mask_to_intervals, median_dt, video_path_at


def mouth_and_scale(features: pd.DataFrame, shoulder_min_conf: float = 0.3, default_scale: float = 0.25, scale_smooth_s: float = 10.0) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per-sample mouth point and body scale (shoulder width, else 2.2x face width, else default)."""
    t = features["t_unix"].to_numpy(dtype=float)
    mx, my = col(features, "mouth_x"), col(features, "mouth_y")
    nx, ny = col(features, "pose_nose_x"), col(features, "pose_nose_y")
    lex, ley, rex, rey = col(features, "pose_left_eye_x"), col(features, "pose_left_eye_y"), col(features, "pose_right_eye_x"), col(features, "pose_right_eye_y")
    eye_dist = np.hypot(lex - rex, ley - rey)
    fallback_y = ny + 0.6 * np.nan_to_num(eye_dist, nan=0.0)
    mouth_x = np.where(np.isfinite(mx), mx, nx)
    mouth_y = np.where(np.isfinite(my), my, fallback_y)
    lsx, lsy, lsc = col(features, "pose_left_shoulder_x"), col(features, "pose_left_shoulder_y"), col(features, "pose_left_shoulder_c", 0.0)
    rsx, rsy, rsc = col(features, "pose_right_shoulder_x"), col(features, "pose_right_shoulder_y"), col(features, "pose_right_shoulder_c", 0.0)
    shoulder = np.where((lsc >= shoulder_min_conf) & (rsc >= shoulder_min_conf), np.hypot(lsx - rsx, lsy - rsy), np.nan)
    face_w = col(features, "face_width") * 2.2
    scale = np.where(np.isfinite(shoulder), shoulder, face_w)
    n = max(1, int(round(scale_smooth_s / median_dt(t))))
    scale = pd.Series(scale).rolling(n, center=True, min_periods=1).median().to_numpy()
    scale = np.where(np.isfinite(scale) & (scale > 1e-3), scale, default_scale)
    return mouth_x, mouth_y, scale


def hand_candidates(features: pd.DataFrame, max_hands: int = 2, wrist_min_conf: float = 0.3, wrist_factor: float = 1.6) -> List[Dict[str, Any]]:
    """Candidate hand points: ``{'name', 'x', 'y', 'factor', 'pinch'}`` arrays (distance is divided by ``factor``)."""
    out: List[Dict[str, Any]] = []
    for i in range(max_hands):
        if f"hand{i}_tip_x" in features.columns:
            pinch = col(features, f"hand{i}_pinch")
            out.append({"name": f"mp_hand{i}_tip", "x": col(features, f"hand{i}_tip_x"), "y": col(features, f"hand{i}_tip_y"), "factor": 1.0, "pinch": pinch})
            out.append({"name": f"mp_hand{i}_center", "x": col(features, f"hand{i}_cx"), "y": col(features, f"hand{i}_cy"), "factor": 1.2, "pinch": pinch})
    ## END for i in range(max_hands)...

    for side in ("left", "right"):
        if f"pose_{side}_wrist_x" in features.columns:
            c = col(features, f"pose_{side}_wrist_c", 0.0)
            out.append({"name": f"pose_{side}_wrist", "x": np.where(c >= wrist_min_conf, col(features, f"pose_{side}_wrist_x"), np.nan), "y": np.where(c >= wrist_min_conf, col(features, f"pose_{side}_wrist_y"), np.nan), "factor": float(wrist_factor), "pinch": np.full(len(features), np.nan)})
    ## END for side in ("left", "right")...

    return out


def hand_mouth_distance(features: pd.DataFrame, params: Mapping[str, Any]) -> pd.DataFrame:
    """Per-sample normalized hand-mouth distance (in body-scale units) and the closest hand point."""
    mouth_x, mouth_y, scale = mouth_and_scale(features, shoulder_min_conf=float(params.get("shoulder_min_conf", 0.3)), default_scale=float(params.get("default_scale", 0.25)))
    cands = hand_candidates(features, max_hands=int(params.get("max_hands", 2)), wrist_min_conf=float(params.get("wrist_min_conf", 0.3)), wrist_factor=float(params.get("wrist_factor", 1.6)))
    n = len(features)
    if not cands:
        return pd.DataFrame({"t_unix": features["t_unix"].to_numpy(), "dist": np.full(n, np.nan), "hand_x": np.full(n, np.nan), "hand_y": np.full(n, np.nan), "pinch": np.full(n, np.nan), "source": np.array([None] * n, dtype=object), "mouth_x": mouth_x, "mouth_y": mouth_y, "scale": scale})
    dists = np.vstack([np.hypot(c["x"] - mouth_x, c["y"] - mouth_y) / c["factor"] / scale for c in cands])
    all_nan = np.all(~np.isfinite(dists), axis=0)
    best = np.argmin(np.where(np.isfinite(dists), dists, np.inf), axis=0)
    rows = np.arange(n)
    hx = np.vstack([c["x"] for c in cands])[best, rows]
    hy = np.vstack([c["y"] for c in cands])[best, rows]
    pinch = np.vstack([c["pinch"] for c in cands])[best, rows]
    dist = dists[best, rows]
    names = np.array([c["name"] for c in cands], dtype=object)[best]
    dist[all_nan] = np.nan
    hx[all_nan] = np.nan
    hy[all_nan] = np.nan
    names[all_nan] = None
    return pd.DataFrame({"t_unix": features["t_unix"].to_numpy(), "dist": dist, "hand_x": hx, "hand_y": hy, "pinch": pinch, "source": names, "mouth_x": mouth_x, "mouth_y": mouth_y, "scale": scale})


@register_detector
class HandToMouthDetector(BehaviorDetector):
    """Label ``hand_to_mouth``: hand within ``near_on`` body-scale units of the mouth for
    ``min_duration_s``..``max_duration_s``, with an approach from (and retreat to) >= ``far_threshold``
    within ``approach_window_s`` (rejects resting a hand on the chin).

    ``aux['samples']``: per-sample distance frame; ``aux['candidates']``: one row per gesture.
    """

    id = "hand_to_mouth"
    version = "1"
    requires_extractors = ("yolo_pose",)
    labels = ("hand_to_mouth",)
    default_params: Dict[str, Any] = {"near_on": 0.35, "near_off": 0.5, "far_threshold": 0.8, "approach_window_s": 4.0, "require_approach": True, "min_duration_s": 0.4, "max_duration_s": 10.0, "merge_gap_s": 0.75, "max_gap_s": 2.0, "max_hands": 2, "wrist_min_conf": 0.3, "wrist_factor": 1.6, "shoulder_min_conf": 0.3, "default_scale": 0.25, "timeseries_bin_s": 2.0}
    description = "Hand-to-mouth gestures (approach, contact, retreat)."

    def detect(self, features: pd.DataFrame, params: Mapping[str, Any], upstream: Mapping[str, DetectorOutput]) -> DetectorOutput:
        samples = hand_mouth_distance(features, params)
        t = samples["t_unix"].to_numpy(dtype=float)
        dist = samples["dist"].to_numpy(dtype=float)
        near = hysteresis(np.where(np.isfinite(dist), -dist, np.nan), -float(params["near_on"]), -float(params["near_off"]))
        near &= np.isfinite(dist)
        spans = mask_to_intervals(t, near, max_gap_s=float(params["max_gap_s"]), merge_gap_s=float(params["merge_gap_s"]), min_duration_s=float(params["min_duration_s"]), max_duration_s=float(params["max_duration_s"]))
        window = float(params["approach_window_s"])
        far = float(params["far_threshold"])
        records: List[Dict[str, Any]] = []
        cand_rows: List[Dict[str, Any]] = []
        for start, end, i0, i1 in spans:
            pre = (t >= start - window) & (t < start)
            post = (t > end) & (t <= end + window)
            pre_max = float(np.nanmax(dist[pre])) if np.isfinite(dist[pre]).any() else np.nan
            post_max = float(np.nanmax(dist[post])) if np.isfinite(dist[post]).any() else np.nan
            approached = np.isfinite(pre_max) and pre_max >= far and np.isfinite(post_max) and post_max >= far
            if bool(params["require_approach"]) and not approached:
                continue
            seg = dist[i0:i1 + 1]
            min_d = float(np.nanmin(seg)) if np.isfinite(seg).any() else np.nan
            pinch_seg = samples["pinch"].to_numpy(dtype=float)[i0:i1 + 1]
            min_pinch = float(np.nanmin(pinch_seg)) if np.isfinite(pinch_seg).any() else np.nan
            srcs = samples["source"].iloc[i0:i1 + 1].dropna()
            source = str(srcs.mode().iloc[0]) if len(srcs) else None
            conf = float(np.clip(1.0 - (min_d / max(float(params["near_on"]), 1e-6)) * 0.5, 0.0, 1.0)) if np.isfinite(min_d) else 0.0
            meta = {"min_dist": min_d, "min_pinch": min_pinch, "hand_source": source, "approach_max_dist": pre_max, "retreat_max_dist": post_max}
            records.append({"start_unix": start, "end_unix": end, "label": "hand_to_mouth", "confidence": conf, "video_path": video_path_at(features, start), "meta": meta})
            cand_rows.append({"start_unix": start, "end_unix": end, "i0": i0, "i1": i1, "confidence": conf, **meta})
        ## END for start, end, i0, i1 in spans...

        bin_s = float(params["timeseries_bin_s"])
        bins = bin_times(t, bin_s, origin=0.0)
        g = pd.DataFrame({"bin": bins, "dist": dist}).groupby("bin")["dist"].min()
        timeseries = make_timeseries_df((g.index.to_numpy() + 0.5) * bin_s, {"hand_mouth_dist": g.to_numpy()}, self.id)
        candidates = pd.DataFrame(cand_rows, columns=["start_unix", "end_unix", "i0", "i1", "confidence", "min_dist", "min_pinch", "hand_source", "approach_max_dist", "retreat_max_dist"])
        return DetectorOutput(intervals=make_intervals_df(records, self.id), timeseries=timeseries, aux={"samples": samples, "candidates": candidates})


__all__ = ["mouth_and_scale", "hand_candidates", "hand_mouth_distance", "HandToMouthDetector"]
