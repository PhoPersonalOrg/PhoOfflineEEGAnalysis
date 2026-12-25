"""Base types for Batch Lab result viewers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, List, Optional, Sequence

from PyQt5.QtWidgets import QWidget

if TYPE_CHECKING:
    from phoofflineeeganalysis.batch_lab.context import BatchLabContext


class ResultViewerBase(QWidget):
    """Qt widget that visualizes one computation node across a lab selection."""

    node_id: str = ""
    display_name: str = ""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._lab: Optional["BatchLabContext"] = None


    def set_lab(self, lab: "BatchLabContext") -> None:
        self._lab = lab
        self.refresh()


    def refresh(self) -> None:
        """Reload data from ``self._lab`` and redraw. Subclasses implement."""
        raise NotImplementedError


__all__ = ["ResultViewerBase"]
