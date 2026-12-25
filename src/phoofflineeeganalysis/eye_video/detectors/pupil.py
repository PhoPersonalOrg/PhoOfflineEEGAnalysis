"""Pupil diameter/area and center timeseries from mEYE and classical ellipse extractors."""

from __future__ import annotations

from typing import Any, Dict, Mapping

import pandas as pd

from phoofflineeeganalysis.behavior_video.intervals import col, make_timeseries_df
from phoofflineeeganalysis.eye_video.detectors.base import DetectorOutput, EyeDetector, register_detector


@register_detector
class PupilDetector(EyeDetector):
    id = "pupil"
    version = "1"
    requires_extractors = ("meye_onnx",)
    labels = ()
    default_params: Dict[str, Any] = {}
    description = "Pupil area/diameter and center timeseries (raw + processed) from both trackers."

    def can_run(self, features: pd.DataFrame) -> bool:
        if features is None or features.empty:
            return False
        present = set(features.attrs.get("extractor_ids", []))
        return ("meye_onnx" in present) or ("classical_ellipse" in present) or ("pupil_area" in features.columns) or ("ellipse_diameter" in features.columns)


    def detect(self, features: pd.DataFrame, params: Mapping[str, Any], upstream: Mapping[str, DetectorOutput]) -> DetectorOutput:
        t = features["t_unix"].to_numpy(dtype=float)
        series: Dict[str, Any] = {
            "meye_pupil_area": col(features, "pupil_area"),
            "meye_processed_pupil": col(features, "processed_pupil"),
            "meye_pupil_x": col(features, "pupil_x"),
            "meye_pupil_y": col(features, "pupil_y"),
            "ellipse_diameter": col(features, "ellipse_diameter"),
            "ellipse_processed_diameter": col(features, "processed_ellipse_diameter"),
            "ellipse_x": col(features, "ellipse_x"),
            "ellipse_y": col(features, "ellipse_y"),
        }
        return DetectorOutput(timeseries=make_timeseries_df(t, series, self.id))
