"""Debounced, cached, off-thread path field with status coloring."""

from __future__ import annotations

import threading
from typing import Dict, Optional

from PyQt5.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, pyqtSignal
from PyQt5.QtWidgets import QLineEdit, QWidget

from phoofflineeeganalysis.offline_data_manager.ui.design_tokens import DesignTokens
from phoofflineeeganalysis.offline_data_manager.ui.path_status import PathStatus, PathStatusKind, classify_path

_CACHE_LOCK = threading.Lock()
_STATUS_CACHE: Dict[Tuple[str, bool, bool], PathStatus] = {}

_STATUS_TOOLTIPS = {
    PathStatusKind.EMPTY: "Path is empty.",
    PathStatusKind.INVALID: "Path is not valid on this platform.",
    PathStatusKind.INACCESSIBLE: "Path is missing or inaccessible.",
    PathStatusKind.CREATABLE: "Path does not exist yet and can be created.",
    PathStatusKind.OK: "Path exists and is accessible.",
}


def clear_path_status_cache() -> None:
    """Drop cached path classifications. Used by tests and after bulk path edits."""
    with _CACHE_LOCK:
        _STATUS_CACHE.clear()


def cached_classify_path(path_text: str, *, expect_dir: bool, allow_create: bool) -> PathStatus:
    """Return a cached classification, probing the filesystem on a cache miss."""
    normalized = str(path_text or "").strip()
    key = (normalized, bool(expect_dir), bool(allow_create))
    with _CACHE_LOCK:
        cached = _STATUS_CACHE.get(key)
    if cached is not None:
        return cached
    result = classify_path(normalized, expect_dir=expect_dir, allow_create=allow_create)
    with _CACHE_LOCK:
        _STATUS_CACHE[key] = result
    return result


class _PathProbeBridge(QObject):
    """GUI-thread receiver for background path probes."""

    finished = pyqtSignal(int, object)


class _PathProbeRunnable(QRunnable):
    """Run ``classify_path`` off the GUI thread and emit the result."""

    def __init__(self, generation: int, path_text: str, expect_dir: bool, allow_create: bool, bridge: _PathProbeBridge):
        super().__init__()
        self._generation = int(generation)
        self._path_text = str(path_text)
        self._expect_dir = bool(expect_dir)
        self._allow_create = bool(allow_create)
        self._bridge = bridge
        self.setAutoDelete(True)


    def run(self) -> None:
        try:
            result = cached_classify_path(self._path_text, expect_dir=self._expect_dir, allow_create=self._allow_create)
        except Exception as exc:
            result = PathStatus(PathStatusKind.INACCESSIBLE, f"Path probe failed: {exc}", str(self._path_text).strip())
        self._bridge.finished.emit(self._generation, result)


class PathLineEdit(QLineEdit):
    """Path editor that classifies platform validity, existence, and access without blocking the UI."""

    pathStatusChanged = pyqtSignal(str)

    DEBOUNCE_MS = 200
    PROBE_TIMEOUT_MS = 1500

    def __init__(self, text: str = "", parent: Optional[QWidget] = None, *, expect_dir: bool = False, allow_create: bool = False, allow_empty: bool = True):
        super().__init__(str(text or ""), parent)
        self._expect_dir = bool(expect_dir)
        self._allow_create = bool(allow_create)
        self._allow_empty = bool(allow_empty)
        self._generation = 0
        self._status = PathStatusKind.EMPTY
        self._probe_bridge = _PathProbeBridge(self)
        self._probe_bridge.finished.connect(self._on_probe_finished, Qt.QueuedConnection)

        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(self.DEBOUNCE_MS)
        self._debounce_timer.timeout.connect(self._start_probe)

        self._timeout_timer = QTimer(self)
        self._timeout_timer.setSingleShot(True)
        self._timeout_timer.setInterval(self.PROBE_TIMEOUT_MS)
        self._timeout_timer.timeout.connect(self._on_probe_timeout)

        self.textChanged.connect(self._on_text_changed)
        self._apply_status(PathStatus(PathStatusKind.EMPTY, _STATUS_TOOLTIPS[PathStatusKind.EMPTY], ""))
        if self.text().strip():
            self._start_probe()
        else:
            self._on_text_changed(self.text())
        self.setCursorPosition(0)


    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.setCursorPosition(0)


    def path_status(self) -> str:
        return str(self._status.value)


    def expect_dir(self) -> bool:
        return self._expect_dir


    def allow_create(self) -> bool:
        return self._allow_create


    def refresh_path_status(self) -> None:
        """Re-probe the current text immediately."""
        self._debounce_timer.stop()
        self._start_probe()


    def _on_text_changed(self, _text: str) -> None:
        stripped = self.text().strip()
        if not stripped:
            self._debounce_timer.stop()
            self._timeout_timer.stop()
            self._generation += 1
            self._apply_status(PathStatus(PathStatusKind.EMPTY, _STATUS_TOOLTIPS[PathStatusKind.EMPTY], ""))
            return
        self._debounce_timer.start()


    def _start_probe(self) -> None:
        stripped = self.text().strip()
        if not stripped:
            self._apply_status(PathStatus(PathStatusKind.EMPTY, _STATUS_TOOLTIPS[PathStatusKind.EMPTY], ""))
            return
        self._generation += 1
        generation = self._generation
        self._timeout_timer.start()
        runnable = _PathProbeRunnable(generation, stripped, self._expect_dir, self._allow_create, self._probe_bridge)
        QThreadPool.globalInstance().start(runnable)


    def _on_probe_timeout(self) -> None:
        if not self.text().strip():
            return
        timeout_status = PathStatus(PathStatusKind.INACCESSIBLE, "Path probe timed out.", self.text().strip())
        self._apply_status(timeout_status)


    def _on_probe_finished(self, generation: int, result: object) -> None:
        if int(generation) != self._generation:
            return
        self._timeout_timer.stop()
        if not isinstance(result, PathStatus):
            result = PathStatus(PathStatusKind.INACCESSIBLE, "Path probe returned an unexpected result.", self.text().strip())
        if result.kind != PathStatusKind.EMPTY and result.normalized and result.normalized != self.text().strip():
            return
        self._apply_status(result)


    def _apply_status(self, result: PathStatus) -> None:
        self._status = result.kind
        self.setStyleSheet(DesignTokens.path_line_edit_qss(result.kind.value))
        tooltip = result.message or _STATUS_TOOLTIPS.get(result.kind, "")
        self.setToolTip(tooltip)
        self.pathStatusChanged.emit(result.kind.value)


__all__ = ["PathLineEdit", "cached_classify_path", "clear_path_status_cache"]
