"""Interaction detector protocol + registry. Detectors are pure pandas over a day of events."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Type

import pandas as pd

from phoofflineeeganalysis.behavior_video.intervals import empty_intervals_df, empty_timeseries_df


@dataclass
class DetectorOutput:
    intervals: pd.DataFrame = field(default_factory=empty_intervals_df)
    timeseries: pd.DataFrame = field(default_factory=empty_timeseries_df)
    aux: Dict[str, Any] = field(default_factory=dict)


class InteractionDetector:
    id: str = ""
    version: str = "1"
    default_params: Dict[str, Any] = {}
    description: str = ""

    def merge_params(self, overrides: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        merged = dict(self.default_params or {})
        if overrides:
            merged.update(dict(overrides))
        return merged


    def params_digest(self, params: Mapping[str, Any]) -> str:
        payload = json.dumps({"id": self.id, "version": self.version, "params": dict(params)}, sort_keys=True, default=str)
        return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


    def detect(self, events: pd.DataFrame, params: Mapping[str, Any], upstream: Mapping[str, DetectorOutput]) -> DetectorOutput:
        raise NotImplementedError(f"{type(self).__name__}.detect must be implemented")


_DETECTORS: Dict[str, Type[InteractionDetector]] = {}


def register_detector(cls: Type[InteractionDetector]) -> Type[InteractionDetector]:
    if not cls.id:
        raise ValueError(f"{cls.__name__} must define a non-empty `id`")
    existing = _DETECTORS.get(cls.id)
    if existing is not None and existing is not cls and existing.__qualname__ != cls.__qualname__:
        raise ValueError(f"Duplicate detector id {cls.id!r}: {existing} vs {cls}")
    _DETECTORS[cls.id] = cls
    return cls


def unregister_detector(detector_id: str) -> None:
    _DETECTORS.pop(detector_id, None)


def get_detector(detector_id: str) -> InteractionDetector:
    from phoofflineeeganalysis.interaction_events import detectors as _builtin  # noqa: F401

    if detector_id not in _DETECTORS:
        raise KeyError(f"Unknown detector {detector_id!r}; registered={sorted(_DETECTORS)}")
    return _DETECTORS[detector_id]()


def registered_detector_ids() -> tuple:
    from phoofflineeeganalysis.interaction_events import detectors as _builtin  # noqa: F401

    return tuple(sorted(_DETECTORS))


def order_detectors(detector_ids: Sequence[str]) -> List[str]:
    seen = []
    for did in detector_ids:
        if did not in seen:
            seen.append(str(did))
    ## END for did in detector_ids...

    return seen
