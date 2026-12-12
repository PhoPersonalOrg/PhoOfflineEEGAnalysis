"""Batch Lab result viewers."""

from phoofflineeeganalysis.batch_lab.viewers.base import ResultViewerBase
from phoofflineeeganalysis.batch_lab.viewers.eeg_manifold import EEGManifoldBatchViewer
from phoofflineeeganalysis.batch_lab.viewers.registry import ensure_default_viewers, get_viewer_class, register_viewer, registered_node_ids

__all__ = [
    "ResultViewerBase",
    "EEGManifoldBatchViewer",
    "register_viewer",
    "get_viewer_class",
    "registered_node_ids",
    "ensure_default_viewers",
]
