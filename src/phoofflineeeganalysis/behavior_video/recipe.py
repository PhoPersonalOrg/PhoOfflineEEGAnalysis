"""Behavior recipe: which extractors/detectors run and with which params (``process_defaults['behavior_recipe']``)."""

from __future__ import annotations

import importlib
from copy import deepcopy
from typing import Any, Dict, List, Mapping, Optional

from phoofflineeeganalysis.behavior_video.timeutils import DEFAULT_BEHAVIOR_TIMEZONE

DEFAULT_BEHAVIOR_RECIPE: Dict[str, Any] = {
    "sample_fps": 4.0,
    "resize_max": 640,
    "batch_size": 32,
    "device": "auto",
    "timezone": DEFAULT_BEHAVIOR_TIMEZONE,
    "naive_datetime_tz": DEFAULT_BEHAVIOR_TIMEZONE,
    "categories": ["WebcamRecordings"],
    "include_duplicates": False,
    "output_root": None,
    "enabled_extractors": ["yolo_objects", "motion_energy", "yolo_pose", "mediapipe_hands_face"],
    "enabled_detectors": ["presence", "movement", "hand_to_mouth", "drinking", "medication_candidate"],
    "params_by_extractor": {},
    "params_by_detector": {},
    "plugin_modules": [],
    "max_gap_s": 5.0,
    "max_duration_s": None,
}

_LIST_KEYS = ("categories", "enabled_extractors", "enabled_detectors", "plugin_modules")
_DICT_OF_DICT_KEYS = ("params_by_extractor", "params_by_detector")


def normalize_behavior_recipe(raw: Optional[Mapping[str, Any]] = None, **overrides: Any) -> Dict[str, Any]:
    """Deep-copied recipe with defaults filled; ``overrides`` are applied last (same merge rules)."""
    base = deepcopy(DEFAULT_BEHAVIOR_RECIPE)
    for layer in (raw, overrides):
        if not isinstance(layer, Mapping):
            continue
        for key, value in layer.items():
            if value is None and key != "output_root":
                continue
            if key in _LIST_KEYS:
                base[key] = [value] if isinstance(value, str) else [str(v) for v in list(value)]
            elif key in _DICT_OF_DICT_KEYS and isinstance(value, Mapping):
                merged = dict(base.get(key) or {})
                for node_id, params in value.items():
                    if isinstance(params, Mapping):
                        merged[str(node_id)] = {**dict(merged.get(str(node_id), {})), **dict(params)}
                ## END for node_id, params in value.items()...

                base[key] = merged
            else:
                base[key] = value
        ## END for key, value in layer.items()...

    ## END for layer in (raw, overrides)...

    return base


def recipe_from_process_defaults(process_defaults: Optional[Mapping[str, Any]], **overrides: Any) -> Dict[str, Any]:
    raw = process_defaults.get("behavior_recipe") if isinstance(process_defaults, Mapping) else None
    return normalize_behavior_recipe(raw, **overrides)


def load_plugin_modules(recipe: Mapping[str, Any]) -> List[str]:
    """Import ``plugin_modules`` so their ``@register_extractor`` / ``@register_detector`` classes register."""
    loaded: List[str] = []
    for mod in recipe.get("plugin_modules") or []:
        importlib.import_module(str(mod))
        loaded.append(str(mod))
    ## END for mod in recipe.get("plugin_modules") or []...

    return loaded


def effective_extractor_ids(recipe: Mapping[str, Any]) -> List[str]:
    """Enabled extractors + those required by enabled detectors, dependency-ordered."""
    from phoofflineeeganalysis.behavior_video.detectors import required_extractors_for
    from phoofflineeeganalysis.behavior_video.extractors import order_extractors

    wanted = list(recipe.get("enabled_extractors") or [])
    for eid in required_extractors_for(recipe.get("enabled_detectors") or []):
        if eid not in wanted:
            wanted.append(eid)
    ## END for eid in required_extractors_for(...)...

    return order_extractors(wanted, recipe.get("params_by_extractor") or {})


__all__ = ["DEFAULT_BEHAVIOR_RECIPE", "normalize_behavior_recipe", "recipe_from_process_defaults", "load_plugin_modules", "effective_extractor_ids"]
