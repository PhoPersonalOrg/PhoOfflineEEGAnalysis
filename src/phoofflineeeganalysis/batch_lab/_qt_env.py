"""Force Qt bindings before pyqtgraph / matplotlib Qt backends import.

The Offline Data Manager uses PyQt5. Without this, pyqtgraph may import PyQt6
and creating a PlotWidget then fails with:
``QWidget: Must construct a QApplication before a QWidget``.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_API", "pyqt5")
os.environ.setdefault("PYQTGRAPH_QT_LIB", "PyQt5")
