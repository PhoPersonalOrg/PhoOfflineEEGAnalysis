"""Eye-open / closed / missing intervals from mEYE eye probability and classical confidence."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping

import numpy as np
import pandas as pd

from phoofflineeeganalysis.behavior_video.intervals import col, make_intervals_df, make_timeseries_df, mask_to_intervals, video_path_at
from phoofflineeeganalysis.eye_video.detectors.base import DetectorOutput, EyeDetector, register_detector


@register_detector
class EyeOpenDetector(EyeDetector):
    id = "eye_open"
    version = "1"
    requires_extractors = ("meye_onnx",)
    labels = ("eye_open", "eye_closed", "eye_missing")
    default_params: Dict[str, Any] = {"eye_thresh": 0.5, "blink_thresh": 0.5, "min_duration_s": 0.1, "max_gap_s": 0.5}
    description = "Whether the eye is open, closed/blinking, or missing from the frame."

    def detect(self, features: pd.DataFrame, params: Mapping[str, Any], upstream: Mapping[str, DetectorOutput]) -> DetectorOutput:
        t = features["t_unix"].to_numpy(dtype=float)
        eye = np.nan_to_num(col(features, "eye_prob", 0.0), nan=0.0)
        blink = np.nan_to_num(col(features, "blink_prob", 0.0), nan=0.0)
        ellipse_conf = np.nan_to_num(col(features, "ellipse_confidence", 0.0), nan=0.0)
        present = (eye >= float(params["eye_thresh"])) | (ellipse_conf >= 0.4)
        closed = present & (blink >= float(params["blink_thresh"]))
        opened = present & ~closed
        missing = ~present
        records: List[Dict[str, Any]] = []
        max_gap = float(params["max_gap_s"])
        min_dur = float(params["min_duration_s"])
        for label, mask, score in (("eye_open", opened, eye), ("eye_closed", closed, blink), ("eye_missing", missing, 1.0 - eye)):
            for start, end, i0, i1 in mask_to_intervals(t, mask, max_gap_s=max_gap, min_duration_s=min_dur):
                records.append({"start_unix": start, "end_unix": end, "label": label, "confidence": float(np.nanmean(score[i0:i1 + 1])), "video_path": video_path_at(features, start)})
            ## END for start, end, i0, i1 in mask_to_intervals(...)...

        ## END for label, mask, score in ...

        return DetectorOutput(intervals=make_intervals_df(records, self.id), timeseries=make_timeseries_df(t, {"eye_prob": eye, "blink_prob": blink}, self.id))
