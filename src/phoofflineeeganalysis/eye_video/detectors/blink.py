"""Blink intervals from mEYE blink probability."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping

import numpy as np
import pandas as pd

from phoofflineeeganalysis.behavior_video.intervals import col, make_intervals_df, make_timeseries_df, mask_to_intervals, video_path_at
from phoofflineeeganalysis.eye_video.detectors.base import DetectorOutput, EyeDetector, register_detector


@register_detector
class BlinkDetector(EyeDetector):
    id = "blink"
    version = "1"
    requires_extractors = ("meye_onnx",)
    labels = ("blink",)
    default_params: Dict[str, Any] = {"blink_thresh": 0.5, "min_duration_s": 0.05, "max_gap_s": 0.2}
    description = "Blink intervals from mEYE blink probability."

    def detect(self, features: pd.DataFrame, params: Mapping[str, Any], upstream: Mapping[str, DetectorOutput]) -> DetectorOutput:
        t = features["t_unix"].to_numpy(dtype=float)
        blink_prob = np.nan_to_num(col(features, "blink_prob", 0.0), nan=0.0)
        mask = blink_prob > float(params["blink_thresh"])
        records: List[Dict[str, Any]] = []
        for start, end, i0, i1 in mask_to_intervals(t, mask, max_gap_s=float(params["max_gap_s"]), min_duration_s=float(params["min_duration_s"])):
            records.append({"start_unix": start, "end_unix": end, "label": "blink", "confidence": float(np.nanmean(blink_prob[i0:i1 + 1])), "video_path": video_path_at(features, start)})
        ## END for start, end, i0, i1 in mask_to_intervals(...)...

        return DetectorOutput(intervals=make_intervals_df(records, self.id), timeseries=make_timeseries_df(t, {"blink_prob": blink_prob}, self.id))
