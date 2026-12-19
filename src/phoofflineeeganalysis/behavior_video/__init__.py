"""Behavior analyses of webcam (desk) recordings.

Two cached stages:
    1. extractors (``behavior_video.extractors``): pre-trained models + heuristics on sampled frames -> per-video feature tables
    2. detectors (``behavior_video.detectors``): pure-pandas interval/event detection on day-stitched features

Entry points: ``BehaviorVideoPipeline`` (library), ``pho-behavior-video`` (CLI),
``OfflineDataManagerService.compute_behavior_videos`` (UI/service).
"""

from phoofflineeeganalysis.behavior_video.recipe import DEFAULT_BEHAVIOR_RECIPE, normalize_behavior_recipe, recipe_from_process_defaults
from phoofflineeeganalysis.behavior_video.store import BehaviorStore
from phoofflineeeganalysis.behavior_video.intervals import INTERVAL_COLUMNS, TIMESERIES_COLUMNS


def __getattr__(name):
    if name in ("BehaviorVideoPipeline", "DayBehaviorResult", "VideoFeatureResult", "BehaviorCancelled"):
        from phoofflineeeganalysis.behavior_video import pipeline

        return getattr(pipeline, name)
    raise AttributeError(name)


__all__ = ["DEFAULT_BEHAVIOR_RECIPE", "normalize_behavior_recipe", "recipe_from_process_defaults", "BehaviorStore", "INTERVAL_COLUMNS", "TIMESERIES_COLUMNS", "BehaviorVideoPipeline", "DayBehaviorResult", "VideoFeatureResult", "BehaviorCancelled"]
