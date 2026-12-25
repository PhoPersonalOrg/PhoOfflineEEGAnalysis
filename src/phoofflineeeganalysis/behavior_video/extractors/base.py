"""Frame feature extractor protocol + registry.

An extractor turns batches of sampled frames into one feature row per frame. Rows from all
extractors are joined on ``frame_idx`` and cached per (video, extractor id, version, params).

Adding an extractor:
    from phoofflineeeganalysis.behavior_video.extractors.base import FrameFeatureExtractor, register_extractor

    @register_extractor
    class MyExtractor(FrameFeatureExtractor):
        id = "my_extractor"
        version = "1"
        default_params = {"threshold": 0.5}

        def process_batch(self, batch, params):
            return [{"my_value": float(frame.mean())} for frame in batch.frames]
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Type

from phoofflineeeganalysis.behavior_video.frame_source import FrameBatch, VideoInfo
from phoofflineeeganalysis.behavior_video.model_backends import backend_available


class FrameFeatureExtractor:
    """Base class: override ``process_batch`` (and optionally ``begin`` / ``end``)."""

    id: str = ""
    version: str = "1"
    requires_backends: Tuple[str, ...] = ()
    requires_extractors: Tuple[str, ...] = ()
    run_after: Tuple[str, ...] = ()
    default_params: Dict[str, Any] = {}
    non_cache_params: Tuple[str, ...] = ("device",)
    description: str = ""

    @classmethod
    def is_available(cls) -> bool:
        return all(backend_available(b) for b in cls.requires_backends)


    def merge_params(self, overrides: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        merged = dict(self.default_params or {})
        if overrides:
            merged.update(dict(overrides))
        return merged


    def params_digest(self, params: Mapping[str, Any]) -> str:
        cache_params = {k: v for k, v in dict(params).items() if k not in self.non_cache_params}
        payload = json.dumps({"id": self.id, "version": self.version, "params": cache_params}, sort_keys=True, default=str)
        return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


    def effective_requires(self, params: Mapping[str, Any]) -> Tuple[str, ...]:
        return tuple(self.requires_extractors)


    def begin(self, info: VideoInfo, params: Mapping[str, Any]) -> None:
        """Called once per video before the first batch."""


    def process_batch(self, batch: FrameBatch, params: Mapping[str, Any]) -> List[Dict[str, Any]]:
        raise NotImplementedError(f"{type(self).__name__}.process_batch must be implemented")


    def end(self) -> None:
        """Called once per video after the last batch (release per-video resources here)."""


_EXTRACTORS: Dict[str, Type[FrameFeatureExtractor]] = {}


def register_extractor(cls: Type[FrameFeatureExtractor]) -> Type[FrameFeatureExtractor]:
    if not cls.id:
        raise ValueError(f"{cls.__name__} must define a non-empty `id`")
    existing = _EXTRACTORS.get(cls.id)
    if existing is not None and existing is not cls and existing.__qualname__ != cls.__qualname__:
        raise ValueError(f"Duplicate extractor id {cls.id!r}: {existing} vs {cls}")
    _EXTRACTORS[cls.id] = cls
    return cls


def unregister_extractor(extractor_id: str) -> None:
    _EXTRACTORS.pop(extractor_id, None)


def get_extractor(extractor_id: str) -> FrameFeatureExtractor:
    from phoofflineeeganalysis.behavior_video import extractors as _builtin  # noqa: F401  (registers built-ins)

    if extractor_id not in _EXTRACTORS:
        raise KeyError(f"Unknown extractor {extractor_id!r}; registered={sorted(_EXTRACTORS)}")
    return _EXTRACTORS[extractor_id]()


def registered_extractor_ids() -> Tuple[str, ...]:
    from phoofflineeeganalysis.behavior_video import extractors as _builtin  # noqa: F401

    return tuple(sorted(_EXTRACTORS))


def order_extractors(extractor_ids: Sequence[str], params_by_extractor: Optional[Mapping[str, Mapping[str, Any]]] = None) -> List[str]:
    """Expand required deps and topologically order by ``requires_extractors`` + ``run_after``."""
    params_by_extractor = params_by_extractor or {}
    wanted: List[str] = []
    stack = list(extractor_ids)
    while stack:
        eid = stack.pop(0)
        if eid in wanted:
            continue
        ext = get_extractor(eid)
        wanted.append(eid)
        stack.extend(ext.effective_requires(ext.merge_params(params_by_extractor.get(eid))))
    ## END while stack...

    ordered: List[str] = []
    visiting = set()

    def _visit(eid: str) -> None:
        if eid in ordered:
            return
        if eid in visiting:
            raise ValueError(f"Extractor dependency cycle at {eid!r}")
        visiting.add(eid)
        ext = get_extractor(eid)
        deps = list(ext.effective_requires(ext.merge_params(params_by_extractor.get(eid)))) + [d for d in ext.run_after if d in wanted]
        for dep in deps:
            _visit(dep)
        ## END for dep in deps...

        visiting.discard(eid)
        ordered.append(eid)

    for eid in wanted:
        _visit(eid)
    ## END for eid in wanted...

    return ordered


__all__ = ["FrameFeatureExtractor", "register_extractor", "unregister_extractor", "get_extractor", "registered_extractor_ids", "order_extractors"]
