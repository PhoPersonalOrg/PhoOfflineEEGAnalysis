"""Qt Batch Analysis Lab shell: selection, result viewers, IPython console, Jupyter handoff."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Union

import phoofflineeeganalysis.batch_lab._qt_env  # noqa: F401  — pin PyQt5 before pyqtgraph / qtconsole
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from phoofflineeeganalysis.batch_lab.context import BatchLabContext
from phoofflineeeganalysis.batch_lab.ui.console import BatchLabConsoleHost
from phoofflineeeganalysis.batch_lab.viewers.registry import ensure_default_viewers, get_viewer_class, registered_node_ids
from phoofflineeeganalysis.offline_data_manager.service import OfflineDataManagerService
from phoofflineeeganalysis.offline_data_manager.ui.design_tokens import DesignTokens


class BatchLabWindow(QMainWindow):
    """Hybrid desktop shell for cross-session batch computation results."""

    def __init__(self, lab: BatchLabContext, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Batch Analysis Lab")
        self.setStyleSheet(DesignTokens.app_stylesheet())
        self.resize(1280, 820)
        self.lab = lab
        ensure_default_viewers()

        central = QWidget(self)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(DesignTokens.Spacing.MD, DesignTokens.Spacing.MD, DesignTokens.Spacing.MD, DesignTokens.Spacing.MD)

        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel("Viewer node:"))
        self.node_combo = QComboBox(self)
        for nid in registered_node_ids():
            cls = get_viewer_class(nid)
            label = getattr(cls, "display_name", nid) if cls else nid
            self.node_combo.addItem(f"{label} ({nid})", nid)
        ## END for nid in registered_node_ids()...

        if self.node_combo.count() == 0:
            self.node_combo.addItem("eeg_manifold", "eeg_manifold")
        self.node_combo.currentIndexChanged.connect(self._on_node_changed)
        toolbar.addWidget(self.node_combo)

        self.btn_refresh = QPushButton("Refresh", self)
        self.btn_refresh.clicked.connect(self.refresh_all)
        toolbar.addWidget(self.btn_refresh)

        self.btn_ensure = QPushButton("Ensure Computed", self)
        self.btn_ensure.setToolTip("Run Offline Data Manager compute for missing/stale sessions in the selection")
        self.btn_ensure.clicked.connect(self._on_ensure_computed)
        toolbar.addWidget(self.btn_ensure)

        self.btn_jupyter = QPushButton("Open in Jupyter", self)
        self.btn_jupyter.setObjectName("PrimaryButton")
        self.btn_jupyter.clicked.connect(self._on_open_jupyter)
        toolbar.addWidget(self.btn_jupyter)
        toolbar.addStretch(1)
        self.cov_lbl = QLabel("", self)
        toolbar.addWidget(self.cov_lbl)
        root.addLayout(toolbar)

        splitter = QSplitter(Qt.Horizontal, self)
        # Left: selection list
        left = QWidget(splitter)
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.addWidget(QLabel("Selection"))
        self.session_list = QListWidget(left)
        left_lay.addWidget(self.session_list, stretch=1)
        splitter.addWidget(left)

        # Center+right vertical: viewer then console
        right_split = QSplitter(Qt.Vertical, splitter)
        self.viewer_host = QWidget(right_split)
        self.viewer_layout = QVBoxLayout(self.viewer_host)
        self.viewer_layout.setContentsMargins(0, 0, 0, 0)
        self._viewer: Optional[QWidget] = None
        right_split.addWidget(self.viewer_host)

        self.console_host = BatchLabConsoleHost(right_split)
        right_split.addWidget(self.console_host)
        right_split.setStretchFactor(0, 3)
        right_split.setStretchFactor(1, 2)
        splitter.addWidget(right_split)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 4)
        root.addWidget(splitter, stretch=1)

        self._rebuild_session_list()
        self._swap_viewer(str(self.node_combo.currentData() or "eeg_manifold"))
        self.console_host.attach_lab(self.lab)
        self._update_coverage_label()


    def _rebuild_session_list(self) -> None:
        self.session_list.clear()
        for rec in self.lab.selection:
            fname = str(rec.get("filename") or Path(str(rec.get("xdf_path") or "")).name)
            status = str(rec.get("status") or "")
            item = QListWidgetItem(f"{fname}  [{status}]" if status else fname)
            item.setData(Qt.UserRole, rec)
            self.session_list.addItem(item)
        ## END for rec in self.lab.selection...


    def _swap_viewer(self, node_id: str) -> None:
        if self._viewer is not None:
            self.viewer_layout.removeWidget(self._viewer)
            self._viewer.deleteLater()
            self._viewer = None
        cls = get_viewer_class(node_id)
        if cls is None:
            placeholder = QLabel(f"No viewer registered for {node_id!r}", self.viewer_host)
            self.viewer_layout.addWidget(placeholder)
            self._viewer = placeholder
            return
        self.lab.active_node_id = node_id
        viewer = cls(parent=self.viewer_host)
        viewer.set_lab(self.lab)
        self.viewer_layout.addWidget(viewer)
        self._viewer = viewer


    def _on_node_changed(self, _idx: int) -> None:
        nid = str(self.node_combo.currentData() or "eeg_manifold")
        self._swap_viewer(nid)
        self._update_coverage_label()


    def refresh_all(self) -> None:
        if self._viewer is not None and hasattr(self._viewer, "refresh"):
            self._viewer.refresh()  # type: ignore[call-arg]
        self._update_coverage_label()


    def _update_coverage_label(self) -> None:
        nid = str(self.node_combo.currentData() or self.lab.active_node_id)
        cov = self.lab.coverage(node_id=nid)
        n_load = int(cov.get("n_loadable") or len(cov.get("loadable_sessions") or []))
        n_un = len(cov.get("unloadable_sessions") or [])
        n_miss = len(cov.get("missing_sessions") or [])
        n_stale = len(cov.get("stale_sessions") or [])
        n_sel = int(cov.get("n_selection") or len(self.lab.selection))
        self.cov_lbl.setText(
            f"{nid}: {n_load}/{n_sel} loadable"
            + (f", {n_un} provenance-only" if n_un else "")
            + (f", {n_miss} missing" if n_miss else "")
            + (f", {n_stale} stale" if n_stale else "")
        )


    def _on_ensure_computed(self) -> None:
        from PyQt5.QtWidgets import QApplication

        nid = str(self.node_combo.currentData() or self.lab.active_node_id)
        cov = self.lab.coverage(node_id=nid)
        n_need = (
            len(cov.get("missing_sessions") or [])
            + len(cov.get("stale_sessions") or [])
            + len(cov.get("unloadable_sessions") or [])
        )
        if n_need == 0:
            QMessageBox.information(
                self,
                "Ensure Computed",
                f"All {cov.get('n_selection', 0)} selected sessions already have a loadable {nid!r} result.",
            )
            self.refresh_all()
            return

        QApplication.setOverrideCursor(Qt.WaitCursor)
        self.statusBar().showMessage(f"Computing {nid} for {n_need} session(s)…")
        try:
            out = self.lab.ensure_computed(nid)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Ensure Computed", str(exc))
            return
        QApplication.restoreOverrideCursor()
        forced = out.get("forced_unloadable") or []
        msg = f"Ran compute for {out.get('n', 0)} session(s)."
        if forced:
            msg += f"\nForce-recomputed (provenance present, no artifact): {len(forced)}"
        if out.get("skipped"):
            msg = f"Nothing to do ({out.get('reason')})."
        QMessageBox.information(self, "Ensure Computed", msg)
        self.refresh_all()
        self.statusBar().showMessage("Ensure Computed finished", 5000)


    def _on_open_jupyter(self) -> None:
        from phoofflineeeganalysis.batch_lab.jupyter_handoff import launch_jupyter_with_lab

        try:
            info = launch_jupyter_with_lab(self.lab)
        except Exception as exc:
            QMessageBox.warning(self, "Open in Jupyter", str(exc))
            return
        self.statusBar().showMessage(f"Jupyter: {info.get('url') or info.get('snapshot')}", 8000)


def open_batch_lab(service: OfflineDataManagerService, selection: Sequence[Union[Dict[str, Any], str, Path]], *, parent: Optional[QWidget] = None) -> BatchLabWindow:
    """Construct and show a BatchLabWindow for *selection*."""
    lab = BatchLabContext.from_service(service, selection=list(selection))
    win = BatchLabWindow(lab, parent=parent)
    win.show()
    return win


__all__ = ["BatchLabWindow", "open_batch_lab"]
