"""Interaction recipe: which detectors run and with which params."""

from __future__ import annotations

import importlib
from copy import deepcopy
from typing import Any, Dict, List, Mapping, Optional

from phoofflineeeganalysis.behavior_video.timeutils import DEFAULT_BEHAVIOR_TIMEZONE

DEFAULT_INTERACTION_RECIPE: Dict[str, Any] = {
    "timezone": DEFAULT_BEHAVIOR_TIMEZONE,
    "categories": ["InteractionEvents"],
    "output_root": None,
    "enabled_detectors": ["app_focus", "window_lifecycle", "ui_actions", "switch_rate"],
    "params_by_detector": {},
    "plugin_modules": [],
    "max_gap_s": 2.0,
}

_LIST_KEYS = ("categories", "enabled_detectors", "plugin_modules")


def normalize_interaction_recipe(raw: Optional[Mapping[str, Any]] = None, **overrides: Any) -> Dict[str, Any]:
    base = deepcopy(DEFAULT_INTERACTION_RECIPE)
    for layer in (raw, overrides):
        if not isinstance(layer, Mapping):
            continue
        for key, value in layer.items():
            if value is None and key != "output_root":
                continue
            if key in _LIST_KEYS:
                base[key] = [value] if isinstance(value, str) else [str(v) for v in list(value)]
            elif key == "params_by_detector" and isinstance(value, Mapping):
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
    raw = process_defaults.get("interaction_recipe") if isinstance(process_defaults, Mapping) else None
    return normalize_interaction_recipe(raw, **overrides)


def load_plugin_modules(recipe: Mapping[str, Any]) -> List[str]:
    loaded: List[str] = []
    for mod in recipe.get("plugin_modules") or []:
        importlib.import_module(str(mod))
        loaded.append(str(mod))
    ## END for mod in recipe.get("plugin_modules") or []...

    return loaded


__all__ = ["DEFAULT_INTERACTION_RECIPE", "normalize_interaction_recipe", "recipe_from_process_defaults", "load_plugin_modules"]
