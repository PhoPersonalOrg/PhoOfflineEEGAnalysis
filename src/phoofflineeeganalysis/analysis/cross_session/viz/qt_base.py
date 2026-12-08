"""Qt base widget for co-located cross-session analysis viewers (Batch Lab)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from PyQt5.QtWidgets import QLabel, QVBoxLayout, QWidget

if TYPE_CHECKING:
    from phoofflineeeganalysis.analysis.cross_session.protocol import CohortResult


class CohortResultViewerBase(QWidget):
    """Qt widget that visualizes a ``CohortResult`` for one analysis id."""

    analysis_id: str = ""
    display_name: str = ""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._result: Optional["CohortResult"] = None
        self._layout = QVBoxLayout(self)
        self._placeholder = QLabel("No cohort result loaded")
        self._layout.addWidget(self._placeholder)


    def set_result(self, result: Optional["CohortResult"]) -> None:
        self._result = result
        self.refresh()


    def refresh(self) -> None:
        """Reload from ``self._result`` and redraw. Subclasses implement."""
        if self._result is None:
            self._placeholder.setText("No cohort result loaded")
            return
        n_tables = len(self._result.tables or {})
        self._placeholder.setText(f"{self.display_name or self.analysis_id}: {n_tables} table(s)")


__all__ = ["CohortResultViewerBase"]
