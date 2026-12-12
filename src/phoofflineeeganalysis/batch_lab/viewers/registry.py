"""Registry mapping computation node_id → ResultViewer widget class."""

from __future__ import annotations

from typing import Dict, List, Optional, Type

from phoofflineeeganalysis.batch_lab.viewers.base import ResultViewerBase
from phoofflineeeganalysis.batch_lab.viewers.cognitive_spectral import CognitiveSpectralBatchViewer
from phoofflineeeganalysis.batch_lab.viewers.eeg_manifold import EEGManifoldBatchViewer

_REGISTRY: Dict[str, Type[ResultViewerBase]] = {}


def register_viewer(cls: Type[ResultViewerBase]) -> Type[ResultViewerBase]:
    nid = getattr(cls, "node_id", "") or ""
    if not nid:
        raise ValueError(f"Viewer {cls!r} missing node_id")
    _REGISTRY[nid] = cls
    return cls


def get_viewer_class(node_id: str) -> Optional[Type[ResultViewerBase]]:
    return _REGISTRY.get(str(node_id))


def registered_node_ids() -> List[str]:
    return sorted(_REGISTRY.keys())


def ensure_default_viewers() -> None:
    if "eeg_manifold" not in _REGISTRY:
        register_viewer(EEGManifoldBatchViewer)
    if "cognitive_spectral" not in _REGISTRY:
        register_viewer(CognitiveSpectralBatchViewer)


# Register built-ins on import
ensure_default_viewers()


__all__ = [
    "register_viewer",
    "get_viewer_class",
    "registered_node_ids",
    "ensure_default_viewers",
]
