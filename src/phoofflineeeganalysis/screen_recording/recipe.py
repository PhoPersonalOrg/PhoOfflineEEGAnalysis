"""Recipe defaults for ddagrab desktop screen-recording analysis."""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

DEFAULT_SCREEN_RECIPE: Dict[str, Any] = dict(output_root=None, cache_dir=None, categories=["ScreenRecordings"])


def normalize_screen_recipe(recipe: Optional[Mapping[str, Any]] = None, **overrides: Any) -> Dict[str, Any]:
    out = dict(DEFAULT_SCREEN_RECIPE)
    if recipe:
        out.update(dict(recipe))
    out.update({k: v for k, v in overrides.items() if v is not None})
    return out


def recipe_from_process_defaults(process_defaults: Optional[Mapping[str, Any]] = None, **overrides: Any) -> Dict[str, Any]:
    raw = None
    if process_defaults:
        raw = process_defaults.get("screen_recipe")
    return normalize_screen_recipe(raw, **overrides)


__all__ = ["DEFAULT_SCREEN_RECIPE", "normalize_screen_recipe", "recipe_from_process_defaults"]
