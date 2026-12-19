"""Behavior detector protocol + registry.

Detectors are cheap, pure-pandas functions of a stitched (multi-clip, single-day) feature table.
They never touch video frames, so changing their params or adding new ones never re-runs models.

Adding a detector (one file, auto-registered on import; list the module in the recipe's
``plugin_modules`` if it lives outside this package):

    from phoofflineeeganalysis.behavior_video.detectors.base import BehaviorDetector, DetectorOutput, register_detector
    from phoofflineeeganalysis.behavior_video.intervals import col, make_intervals_df, mask_to_intervals

    @register_detector
    class PhoneUseDetector(BehaviorDetector):
        id = "phone_use"
        version = "1"
        requires_extractors = ("yolo_objects",)
        default_params = {"conf": 0.4, "min_duration_s": 5.0}

        def detect(self, features, params, upstream):
            t = features["t_unix"].to_numpy()
            mask = col(features, "obj_cell_phone_conf_max", 0.0) >= params["conf"]
            spans = mask_to_intervals(t, mask, min_duration_s=params["min_duration_s"], merge_gap_s=2.0)
            return DetectorOutput(intervals=make_intervals_df([{"start_unix": s, "end_unix": e, "label": "phone_use"} for s, e, _, _ in spans], self.id))
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Type

import pandas as pd

from phoofflineeeganalysis.behavior_video.intervals import empty_intervals_df, empty_timeseries_df


@dataclass
class DetectorOutput:
    """``intervals`` follow ``INTERVAL_COLUMNS``; ``timeseries`` follow ``TIMESERIES_COLUMNS`` (long format).

    ``aux`` holds in-memory per-sample or per-candidate frames for downstream detectors (not persisted).
    """

    intervals: pd.DataFrame = field(default_factory=empty_intervals_df)
    timeseries: pd.DataFrame = field(default_factory=empty_timeseries_df)
    aux: Dict[str, Any] = field(default_factory=dict)


class BehaviorDetector:
    id: str = ""
    version: str = "1"
    requires_extractors: Tuple[str, ...] = ()
    requires_detectors: Tuple[str, ...] = ()
    optional_detectors: Tuple[str, ...] = ()
    default_params: Dict[str, Any] = {}
    labels: Tuple[str, ...] = ()
    description: str = ""

    def merge_params(self, overrides: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        merged = dict(self.default_params or {})
        if overrides:
            merged.update(dict(overrides))
        return merged


    def params_digest(self, params: Mapping[str, Any]) -> str:
        payload = json.dumps({"id": self.id, "version": self.version, "params": dict(params)}, sort_keys=True, default=str)
        return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


    def can_run(self, features: pd.DataFrame) -> bool:
        """Default: at least one column produced by each required extractor is present."""
        if features is None or features.empty:
            return False
        present = set(features.attrs.get("extractor_ids", []))
        return all(e in present for e in self.requires_extractors) if present else True


    def detect(self, features: pd.DataFrame, params: Mapping[str, Any], upstream: Mapping[str, DetectorOutput]) -> DetectorOutput:
        raise NotImplementedError(f"{type(self).__name__}.detect must be implemented")


_DETECTORS: Dict[str, Type[BehaviorDetector]] = {}


def register_detector(cls: Type[BehaviorDetector]) -> Type[BehaviorDetector]:
    if not cls.id:
        raise ValueError(f"{cls.__name__} must define a non-empty `id`")
    existing = _DETECTORS.get(cls.id)
    if existing is not None and existing is not cls and existing.__qualname__ != cls.__qualname__:
        raise ValueError(f"Duplicate detector id {cls.id!r}: {existing} vs {cls}")
    _DETECTORS[cls.id] = cls
    return cls


def unregister_detector(detector_id: str) -> None:
    _DETECTORS.pop(detector_id, None)


def get_detector(detector_id: str) -> BehaviorDetector:
    from phoofflineeeganalysis.behavior_video import detectors as _builtin  # noqa: F401  (registers built-ins)

    if detector_id not in _DETECTORS:
        raise KeyError(f"Unknown detector {detector_id!r}; registered={sorted(_DETECTORS)}")
    return _DETECTORS[detector_id]()


def registered_detector_ids() -> Tuple[str, ...]:
    from phoofflineeeganalysis.behavior_video import detectors as _builtin  # noqa: F401

    return tuple(sorted(_DETECTORS))


def order_detectors(detector_ids: Sequence[str]) -> List[str]:
    """Expand ``requires_detectors`` and topologically order (``optional_detectors`` only order, never add)."""
    wanted: List[str] = []
    stack = list(detector_ids)
    while stack:
        did = stack.pop(0)
        if did in wanted:
            continue
        wanted.append(did)
        stack.extend(get_detector(did).requires_detectors)
    ## END while stack...

    ordered: List[str] = []
    visiting = set()

    def _visit(did: str) -> None:
        if did in ordered:
            return
        if did in visiting:
            raise ValueError(f"Detector dependency cycle at {did!r}")
        visiting.add(did)
        det = get_detector(did)
        for dep in list(det.requires_detectors) + [d for d in det.optional_detectors if d in wanted]:
            _visit(dep)
        ## END for dep in ...

        visiting.discard(did)
        ordered.append(did)

    for did in wanted:
        _visit(did)
    ## END for did in wanted...

    return ordered


def required_extractors_for(detector_ids: Sequence[str]) -> List[str]:
    out: List[str] = []
    for did in order_detectors(detector_ids):
        for eid in get_detector(did).requires_extractors:
            if eid not in out:
                out.append(eid)
        ## END for eid in get_detector(did).requires_extractors...

    ## END for did in order_detectors(detector_ids)...

    return out


__all__ = ["DetectorOutput", "BehaviorDetector", "register_detector", "unregister_detector", "get_detector", "registered_detector_ids", "order_detectors", "required_extractors_for"]
