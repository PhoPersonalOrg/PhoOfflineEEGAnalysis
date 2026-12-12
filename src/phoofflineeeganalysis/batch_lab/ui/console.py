"""IPython QtConsole dock with a pre-bound ``lab`` object."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from PyQt5.QtWidgets import QVBoxLayout, QWidget

if TYPE_CHECKING:
    from phoofflineeeganalysis.batch_lab.context import BatchLabContext


def create_ipython_widget(lab: "BatchLabContext", parent: Optional[QWidget] = None) -> QWidget:
    """Return an embedded IPython QtConsole widget with ``lab`` in user_ns.

    Falls back to a plain QLabel if qtconsole/ipykernel cannot be imported or
    if constructing the in-process kernel fails (common when Qt bindings clash).
    """
    import phoofflineeeganalysis.batch_lab._qt_env  # noqa: F401

    from PyQt5.QtWidgets import QApplication, QLabel

    if QApplication.instance() is None:
        lbl = QLabel("IPython QtConsole unavailable: no QApplication.\nUse Jupyter handoff instead.", parent)
        lbl.setWordWrap(True)
        return lbl

    try:
        from qtconsole.inprocess import QtInProcessKernelManager
        from qtconsole.rich_jupyter_widget import RichJupyterWidget
    except Exception as exc:
        lbl = QLabel(f"IPython QtConsole unavailable:\n{exc}\n\nUse Jupyter handoff instead.", parent)
        lbl.setWordWrap(True)
        return lbl

    try:
        km = QtInProcessKernelManager()
        km.start_kernel(show_banner=False)
        kernel = km.kernel
        kernel.gui = "qt"
        kernel.shell.push({"lab": lab})
        kernel.shell.push({"__batch_lab__": lab})

        client = km.client()
        client.start_channels()

        widget = RichJupyterWidget(parent)
        widget.kernel_manager = km
        widget.kernel_client = client
        try:
            widget.set_default_style(colors="linux")
        except Exception:
            pass
        try:
            client.execute(
                "print('Batch Lab ready. Bound object: lab')\n"
                "print('  lab.selection, lab.coverage(), lab.load_results(), lab.ensure_computed()')\n"
                "print('  lab.run_cross_session(\"monday_tuesday_pair\", days=92)')\n"
                "print('  lab.manifold_dataframe(path), lab.write_snapshot(path)')"
            )
        except Exception:
            pass
        widget._batch_lab_km = km  # type: ignore[attr-defined]
        widget._batch_lab_client = client  # type: ignore[attr-defined]
        return widget
    except Exception as exc:
        lbl = QLabel(f"IPython QtConsole failed to start:\n{exc}\n\nUse Open in Jupyter instead.", parent)
        lbl.setWordWrap(True)
        return lbl


class BatchLabConsoleHost(QWidget):
    """Thin host that builds the console once a lab is attached."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._console: Optional[QWidget] = None


    def attach_lab(self, lab: "BatchLabContext") -> None:
        if self._console is not None:
            self._layout.removeWidget(self._console)
            self._console.deleteLater()
            self._console = None
        self._console = create_ipython_widget(lab, parent=self)
        self._layout.addWidget(self._console)


__all__ = ["create_ipython_widget", "BatchLabConsoleHost"]
