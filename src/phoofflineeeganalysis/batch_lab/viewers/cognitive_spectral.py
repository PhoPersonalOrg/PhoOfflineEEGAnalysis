"""Cross-session cognitive spectral viewer: overlay time series per metric."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np

import phoofflineeeganalysis.batch_lab._qt_env  # noqa: F401
import pyqtgraph as pg
from PyQt5.QtWidgets import QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from phoofflineeeganalysis.batch_lab.viewers.base import ResultViewerBase

_SESSION_COLORS = [
    (255, 127, 14),
    (31, 119, 180),
    (44, 160, 44),
    (148, 103, 189),
    (214, 39, 40),
    (140, 140, 240),
]

_METRIC_CHOICES = (
    ("aperiodic_exponent", "Aperiodic exponent"),
    ("iaf_hz", "IAF (Hz)"),
    ("alpha_beta_ratio", "Alpha/beta ratio"),
    ("posterior_alpha_suppression_db", "Alpha suppression (dB)"),
)


class CognitiveSpectralBatchViewer(ResultViewerBase):
    """Overlay cognitive spectral time series across selected sessions."""

    node_id = "cognitive_spectral"
    display_name = "Cognitive Spectral"

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        ctrl = QHBoxLayout()
        ctrl.addWidget(QLabel("Metric:"))
        self.metric_combo = QComboBox(self)
        for _key, label in _METRIC_CHOICES:
            self.metric_combo.addItem(label)
        self.metric_combo.currentIndexChanged.connect(lambda _i: self.refresh())
        ctrl.addWidget(self.metric_combo)
        ctrl.addStretch(1)
        self.status_lbl = QLabel("", self)
        ctrl.addWidget(self.status_lbl)
        root.addLayout(ctrl)
        self.plot = pg.PlotWidget(title="Cognitive spectral overlay")
        self.plot.setLabel("bottom", "time (s, session-relative)")
        self.plot.showGrid(x=True, y=True, alpha=0.2)
        self.plot.addLegend(offset=(10, 10))
        self._plot_items: List[Any] = []
        root.addWidget(self.plot, stretch=1)

    def refresh(self) -> None:
        lab = self._lab
        if lab is None or not lab.selection:
            self.status_lbl.setText("No selection")
            self._clear_plot()
            return
        loaded = lab.load_results("cognitive_spectral")
        n_sel = len(lab.selection)
        self.status_lbl.setText(f"{len(loaded)}/{n_sel} loadable")
        metric_key = _METRIC_CHOICES[self.metric_combo.currentIndex()][0]
        self.plot.setLabel("left", metric_key)
        self._clear_plot()
        for i, (name, res) in enumerate(loaded.items()):
            times = res.get("times")
            y = res.get(metric_key)
            if times is None or y is None:
                continue
            t = np.asarray(times, dtype=float)
            yv = np.asarray(y, dtype=float)
            if t.size == 0 or yv.size != t.size:
                continue
            finite = np.isfinite(t) & np.isfinite(yv)
            if not np.any(finite):
                continue
            color = _SESSION_COLORS[i % len(_SESSION_COLORS)]
            pen = pg.mkPen(color=(*color, 200), width=1.2)
            curve = self.plot.plot(t[finite], yv[finite], pen=pen, name=name)
            self._plot_items.append(curve)
        ## END for i, (name, res) in enumerate(loaded.items())...
        self.plot.enableAutoRange(axis=pg.ViewBox.XYAxes, enable=True)

    def _clear_plot(self) -> None:
        for item in self._plot_items:
            try:
                self.plot.removeItem(item)
            except Exception:
                pass
        ## END for item in self._plot_items....
        self._plot_items = []
        try:
            self.plot.clear()
            self.plot.addLegend(offset=(10, 10))
        except Exception:
            pass