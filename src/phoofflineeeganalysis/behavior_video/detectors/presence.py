"""Presence at the desk: YOLO person + face/pose visibility, hysteresis, min-duration merging."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping

import numpy as np
import pandas as pd

from phoofflineeeganalysis.behavior_video.detectors.base import BehaviorDetector, DetectorOutput, register_detector
from phoofflineeeganalysis.behavior_video.intervals import bin_times, col, hysteresis, make_intervals_df, make_timeseries_df, mask_to_intervals, rolling_mean_time, video_path_at


@register_detector
class PresenceDetector(BehaviorDetector):
    """Labels: ``present`` / ``away``. Timeseries: ``presence_frac`` and ``presence_score`` per ``bin_s``.

    Gaps without video coverage (> ``max_gap_s``) are neither present nor away.
    """

    id = "presence"
    version = "1"
    requires_extractors = ("yolo_objects",)
    labels = ("present", "away")
    default_params: Dict[str, Any] = {"on_threshold": 0.5, "off_threshold": 0.3, "smooth_s": 2.0, "min_present_s": 3.0, "min_away_s": 10.0, "max_gap_s": 5.0, "face_weight": 0.9, "min_person_area_frac": 0.02, "bin_s": 60.0}
    description = "Whether the user is at the desk (person/face visible) vs. away."

    def detect(self, features: pd.DataFrame, params: Mapping[str, Any], upstream: Mapping[str, DetectorOutput]) -> DetectorOutput:
        t = features["t_unix"].to_numpy(dtype=float)
        person = np.nan_to_num(col(features, "person_conf_max", 0.0), nan=0.0)
        area = np.nan_to_num(col(features, "person_area_frac", 1.0), nan=0.0)
        person = np.where(area >= float(params["min_person_area_frac"]), person, 0.0)
        face = np.nan_to_num(col(features, "face_present", 0.0), nan=0.0) * float(params["face_weight"])
        pose = np.nan_to_num(col(features, "pose_person_conf", 0.0), nan=0.0)
        score = np.maximum.reduce([person, face, pose])
        smoothed = rolling_mean_time(t, score, float(params["smooth_s"]))
        raw_present = hysteresis(smoothed, float(params["on_threshold"]), float(params["off_threshold"]))
        max_gap = float(params["max_gap_s"])
        present_spans = mask_to_intervals(t, raw_present, max_gap_s=max_gap, merge_gap_s=float(params["min_away_s"]), min_duration_s=float(params["min_present_s"]))
        present_mask = np.zeros(t.shape[0], dtype=bool)
        records: List[Dict[str, Any]] = []
        for start, end, i0, i1 in present_spans:
            present_mask[i0:i1 + 1] = True
            records.append({"start_unix": start, "end_unix": end, "label": "present", "confidence": float(np.nanmean(smoothed[i0:i1 + 1])), "video_path": video_path_at(features, start)})
        ## END for start, end, i0, i1 in present_spans...

        for start, end, i0, i1 in mask_to_intervals(t, ~present_mask, max_gap_s=max_gap):
            records.append({"start_unix": start, "end_unix": end, "label": "away", "confidence": float(1.0 - np.nanmean(smoothed[i0:i1 + 1])), "video_path": video_path_at(features, start)})
        ## END for start, end, i0, i1 in mask_to_intervals(...)...

        bin_s = float(params["bin_s"])
        bins = bin_times(t, bin_s, origin=0.0)
        ts = pd.DataFrame({"bin": bins, "present": present_mask.astype(float), "score": smoothed}).groupby("bin").mean()
        timeseries = make_timeseries_df((ts.index.to_numpy() + 0.5) * bin_s, {"presence_frac": ts["present"].to_numpy(), "presence_score": ts["score"].to_numpy()}, self.id)
        return DetectorOutput(intervals=make_intervals_df(records, self.id), timeseries=timeseries, aux={"present_mask": present_mask, "score": smoothed})


__all__ = ["PresenceDetector"]
