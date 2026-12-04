"""Hybrid Batch Analysis Lab: shared ``lab`` API, Qt viewers, Jupyter handoff.

Keep this package ``__init__`` free of Qt UI imports so compute / artifact-save
paths can ``from phoofflineeeganalysis.batch_lab.artifact_store import ...``
without pulling pyqtgraph / qtconsole into background jobs.
"""

from phoofflineeeganalysis.batch_lab.artifact_store import BatchArtifactStore, default_artifact_root
from phoofflineeeganalysis.batch_lab.context import BatchLabContext

__all__ = [
    "BatchLabContext",
    "BatchArtifactStore",
    "default_artifact_root",
    "BatchLabWindow",
    "open_batch_lab",
    "launch_jupyter_with_lab",
]


def __getattr__(name: str):
    if name in ("BatchLabWindow", "open_batch_lab"):
        from phoofflineeeganalysis.batch_lab.ui.batch_lab_window import BatchLabWindow, open_batch_lab

        return BatchLabWindow if name == "BatchLabWindow" else open_batch_lab
    if name == "launch_jupyter_with_lab":
        from phoofflineeeganalysis.batch_lab.jupyter_handoff import launch_jupyter_with_lab

        return launch_jupyter_with_lab
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
