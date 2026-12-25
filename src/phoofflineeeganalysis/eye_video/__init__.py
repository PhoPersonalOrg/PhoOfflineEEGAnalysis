"""Eye-camera analyses for EyeTrackVR and USB EyeCam recordings.

Two cached stages:
    1. extractors: mEYE ONNX pupillometry + classical OpenCV ellipse tracking
    2. detectors: blink / eye-open intervals and pupil timeseries on day-stitched features

Entry points: ``EyeVideoPipeline`` (library), ``pho-eye-video`` (CLI),
``OfflineDataManagerService.compute_eye_videos`` (UI/service).
"""

from phoofflineeeganalysis.eye_video.recipe import DEFAULT_EYE_RECIPE, normalize_eye_recipe, recipe_from_process_defaults
from phoofflineeeganalysis.eye_video.store import EyeStore
from phoofflineeeganalysis.behavior_video.intervals import INTERVAL_COLUMNS, TIMESERIES_COLUMNS


def __getattr__(name):
    if name in ("EyeVideoPipeline", "DayEyeResult", "VideoFeatureResult", "EyeCancelled"):
        from phoofflineeeganalysis.eye_video import pipeline

        return getattr(pipeline, name)
    raise AttributeError(name)


__all__ = ["DEFAULT_EYE_RECIPE", "normalize_eye_recipe", "recipe_from_process_defaults", "EyeStore", "INTERVAL_COLUMNS", "TIMESERIES_COLUMNS", "EyeVideoPipeline", "DayEyeResult", "VideoFeatureResult", "EyeCancelled"]
