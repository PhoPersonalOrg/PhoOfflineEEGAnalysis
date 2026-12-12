"""Cross-session EEG manifold viewer: overlay, small multiples, scalar strip."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

import phoofflineeeganalysis.batch_lab._qt_env  # noqa: F401  — pin PyQt5 before pyqtgraph
import pyqtgraph as pg
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QComboBox, QHBoxLayout, QLabel, QScrollArea, QTabWidget, QVBoxLayout, QWidget

from phoofflineeeganalysis.batch_lab.viewers.base import ResultViewerBase

if TYPE_CHECKING:
    from phoofflineeeganalysis.batch_lab.context import BatchLabContext

_SESSION_COLORS = [
    (66, 135, 245),
    (245, 130, 66),
    (66, 200, 130),
    (200, 66, 180),
    (230, 200, 60),
    (100, 200, 220),
    (180, 100, 80),
    (140, 140, 240),
]


class EEGManifoldBatchViewer(ResultViewerBase):
    """High-performance pyqtgraph viewer for ``eeg_manifold`` across selected sessions."""

    node_id = "eeg_manifold"
    display_name = "EEG Manifold"

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)

        ctrl = QHBoxLayout()
        ctrl.addWidget(QLabel("Mode:"))
        self.mode_combo = QComboBox(self)
        self.mode_combo.addItems(["Overlay PC1–PC2", "Small multiples", "Scalars"])
        self.mode_combo.currentIndexChanged.connect(lambda _i: self.refresh())
        ctrl.addWidget(self.mode_combo)
        ctrl.addStretch(1)
        self.status_lbl = QLabel("", self)
        ctrl.addWidget(self.status_lbl)
        root.addLayout(ctrl)

        self.stack = QTabWidget(self)
        self.stack.tabBar().hide()

        # Overlay
        self.overlay_plot = pg.PlotWidget(title="Manifold overlay (PC1–PC2)")
        self.overlay_plot.setLabel("bottom", "PC1")
        self.overlay_plot.setLabel("left", "PC2")
        self.overlay_plot.showGrid(x=True, y=True, alpha=0.2)
        self.overlay_plot.addLegend(offset=(10, 10))
        self._overlay_items: List[Any] = []
        self.stack.addTab(self.overlay_plot, "overlay")

        # Small multiples scroll
        self.multi_host = QWidget(self)
        self.multi_layout = QVBoxLayout(self.multi_host)
        self.multi_layout.setContentsMargins(0, 0, 0, 0)
        self.multi_scroll = QScrollArea(self)
        self.multi_scroll.setWidgetResizable(True)
        self.multi_scroll.setWidget(self.multi_host)
        self.stack.addTab(self.multi_scroll, "multi")

        # Scalars table-ish plot
        self.scalar_plot = pg.PlotWidget(title="Manifold scalars (path length / PC1 std)")
        self.scalar_plot.setLabel("bottom", "session")
        self.scalar_plot.showGrid(x=True, y=True, alpha=0.2)
        self.stack.addTab(self.scalar_plot, "scalars")

        root.addWidget(self.stack, stretch=1)


    def refresh(self) -> None:
        lab = self._lab
        mode = self.mode_combo.currentIndex()
        self.stack.setCurrentIndex(mode)
        if lab is None or not lab.selection:
            self.status_lbl.setText("No selection")
            self._clear_overlay()
            return

        loaded = lab.load_results("eeg_manifold")
        n_sel = len(lab.selection)
        cov = lab.coverage(node_id="eeg_manifold")
        n_un = len(cov.get("unloadable_sessions") or [])
        n_miss = len(cov.get("missing_sessions") or []) + len(cov.get("stale_sessions") or [])
        extra = []
        if n_un:
            extra.append(f"{n_un} provenance-only (no artifact — use Ensure Computed)")
        if n_miss:
            extra.append(f"{n_miss} need compute")
        suffix = f" — {'; '.join(extra)}" if extra else ""
        self.status_lbl.setText(f"{len(loaded)}/{n_sel} loadable{suffix}")

        if mode == 0:
            self._draw_overlay(loaded)
        elif mode == 1:
            self._draw_multiples(loaded)
        else:
            self._draw_scalars(loaded)


    def _clear_overlay(self) -> None:
        for item in self._overlay_items:
            try:
                self.overlay_plot.removeItem(item)
            except Exception:
                pass
        ## END for item in self._overlay_items...

        self._overlay_items = []
        try:
            self.overlay_plot.clear()
            self.overlay_plot.addLegend(offset=(10, 10))
        except Exception:
            pass


    def _result_to_xy(self, res: Dict) -> Optional[Tuple[np.ndarray, np.ndarray, np.ndarray]]:
        times = res.get("times")
        emb = res.get("embedding")
        names = list(res.get("component_names") or [])
        if times is None or emb is None:
            return None
        emb_a = np.asarray(emb, dtype=float)
        t = np.asarray(times, dtype=float)
        if emb_a.ndim != 2 or emb_a.shape[0] != t.shape[0] or emb_a.shape[1] < 2:
            return None
        # Prefer PC1/PC2 by name
        ix0, ix1 = 0, 1
        if "PC1" in names and "PC2" in names:
            ix0, ix1 = names.index("PC1"), names.index("PC2")
        x, y = emb_a[:, ix0], emb_a[:, ix1]
        finite = np.isfinite(x) & np.isfinite(y) & np.isfinite(t)
        if not np.any(finite):
            return None
        return x[finite], y[finite], t[finite]


    def _draw_overlay(self, loaded: Dict[str, Dict]) -> None:
        self._clear_overlay()
        for i, (name, res) in enumerate(loaded.items()):
            xy = self._result_to_xy(res)
            if xy is None:
                continue
            x, y, t = xy
            color = _SESSION_COLORS[i % len(_SESSION_COLORS)]
            if t.size > 1:
                t_norm = (t - t.min()) / max(1e-9, float(t.max() - t.min()))
                brushes = [pg.mkBrush(color[0], color[1], color[2], int(80 + 140 * v)) for v in t_norm]
            else:
                brushes = [pg.mkBrush(*color, 180)]
            scatter = pg.ScatterPlotItem(x=x, y=y, size=5, pen=pg.mkPen(None), brush=brushes[0] if len(brushes) == 1 else None, pxMode=True, name=name)
            if len(brushes) > 1:
                scatter.setData(x=x, y=y, brush=brushes)
            self.overlay_plot.addItem(scatter)
            self._overlay_items.append(scatter)
            # Trajectory polyline
            pen = pg.mkPen(color=(*color, 120), width=1)
            curve = self.overlay_plot.plot(x, y, pen=pen)
            self._overlay_items.append(curve)
        ## END for i, (name, res) in enumerate(loaded.items())...

        self.overlay_plot.enableAutoRange(axis=pg.ViewBox.XYAxes, enable=True)


    def _draw_multiples(self, loaded: Dict[str, Dict]) -> None:
        while self.multi_layout.count():
            item = self.multi_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        ## END while self.multi_layout.count()...

        # Shared axis limits
        all_x: List[float] = []
        all_y: List[float] = []
        for res in loaded.values():
            xy = self._result_to_xy(res)
            if xy is None:
                continue
            x, y, _t = xy
            all_x.extend(x.tolist())
            all_y.extend(y.tolist())
        ## END for res in loaded.values()...

        x_range = (min(all_x), max(all_x)) if all_x else (-1.0, 1.0)
        y_range = (min(all_y), max(all_y)) if all_y else (-1.0, 1.0)

        for i, (name, res) in enumerate(loaded.items()):
            pw = pg.PlotWidget(title=name)
            pw.setLabel("bottom", "PC1")
            pw.setLabel("left", "PC2")
            pw.setFixedHeight(220)
            xy = self._result_to_xy(res)
            if xy is not None:
                x, y, t = xy
                color = _SESSION_COLORS[i % len(_SESSION_COLORS)]
                if t.size > 1:
                    t_norm = (t - t.min()) / max(1e-9, float(t.max() - t.min()))
                    brushes = [pg.mkBrush(int(40 + 200 * v), int(80 + 100 * (1.0 - v)), int(255 - 180 * v), 200) for v in t_norm]
                else:
                    brushes = [pg.mkBrush(*color, 200)]
                scatter = pg.ScatterPlotItem(size=6, pen=pg.mkPen(None), pxMode=True)
                scatter.setData(x=x, y=y, brush=brushes)
                pw.addItem(scatter)
                pw.plot(x, y, pen=pg.mkPen(color=(*color, 100), width=1))
            pw.setXRange(*x_range, padding=0.05)
            pw.setYRange(*y_range, padding=0.05)
            self.multi_layout.addWidget(pw)
        ## END for i, (name, res) in enumerate(loaded.items())...

        self.multi_layout.addStretch(1)


    def _draw_scalars(self, loaded: Dict[str, Dict]) -> None:
        self.scalar_plot.clear()
        names: List[str] = []
        path_lens: List[float] = []
        pc1_stds: List[float] = []
        for name, res in loaded.items():
            xy = self._result_to_xy(res)
            if xy is None:
                continue
            x, y, _t = xy
            names.append(name)
            diffs = np.sqrt(np.diff(x) ** 2 + np.diff(y) ** 2) if x.size > 1 else np.asarray([0.0])
            path_lens.append(float(np.nansum(diffs)))
            pc1_stds.append(float(np.nanstd(x)))
        ## END for name, res in loaded.items()...

        if not names:
            return
        xs = np.arange(len(names), dtype=float)
        bg1 = pg.BarGraphItem(x=xs - 0.15, height=path_lens, width=0.3, brush=pg.mkBrush(66, 135, 245, 180))
        bg2 = pg.BarGraphItem(x=xs + 0.15, height=pc1_stds, width=0.3, brush=pg.mkBrush(245, 130, 66, 180))
        self.scalar_plot.addItem(bg1)
        self.scalar_plot.addItem(bg2)
        ax = self.scalar_plot.getAxis("bottom")
        ax.setTicks([[(i, n[:18]) for i, n in enumerate(names)]])
        self.scalar_plot.setTitle("path length (blue) vs PC1 std (orange)")


__all__ = ["EEGManifoldBatchViewer"]
