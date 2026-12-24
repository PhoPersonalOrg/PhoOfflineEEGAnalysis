"""Left-to-right wrapping layout used by compact PODM button rows."""

from __future__ import annotations

from typing import List, Optional

from PyQt5.QtCore import QPoint, QRect, QSize, Qt
from PyQt5.QtWidgets import QLayout, QLayoutItem, QSizePolicy, QWidget


class FlowLayout(QLayout):
    """Place widgets left-to-right, wrapping onto the next line when the row runs out of width."""

    def __init__(self, parent: Optional[QWidget] = None, *, h_spacing: int = 6, v_spacing: int = 6):
        super().__init__(parent)
        self._items: List[QLayoutItem] = []
        self._h_spacing = int(h_spacing)
        self._v_spacing = int(v_spacing)
        self.setContentsMargins(0, 0, 0, 0)


    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)


    def count(self) -> int:
        return len(self._items)


    def itemAt(self, index: int) -> Optional[QLayoutItem]:
        if 0 <= index < len(self._items):
            return self._items[index]
        return None


    def takeAt(self, index: int) -> Optional[QLayoutItem]:
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None


    def expandingDirections(self) -> Qt.Orientations:
        return Qt.Orientations()


    def hasHeightForWidth(self) -> bool:
        return True


    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), True)


    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, False)


    def sizeHint(self) -> QSize:
        return self.minimumSize()


    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        ## END for item in self._items...

        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size


    def _horizontal_spacing(self) -> int:
        if self._h_spacing >= 0:
            return self._h_spacing
        return self._smart_spacing(QSizePolicy.PushButton, Qt.Horizontal)


    def _vertical_spacing(self) -> int:
        if self._v_spacing >= 0:
            return self._v_spacing
        return self._smart_spacing(QSizePolicy.PushButton, Qt.Vertical)


    def _smart_spacing(self, control: QSizePolicy.ControlType, orientation: Qt.Orientation) -> int:
        parent = self.parent()
        if parent is None:
            return 6
        if parent.isWidgetType():
            return parent.style().layoutSpacing(control, control, orientation)
        return parent.spacing()


    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        margins = self.contentsMargins()
        effective = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        x = effective.x()
        y = effective.y()
        line_height = 0
        space_x = self._horizontal_spacing()
        space_y = self._vertical_spacing()
        for item in self._items:
            hint = item.sizeHint()
            next_x = x + hint.width() + space_x
            if next_x - space_x > effective.right() and line_height > 0:
                x = effective.x()
                y = y + line_height + space_y
                next_x = x + hint.width() + space_x
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x
            line_height = max(line_height, hint.height())
        ## END for item in self._items...

        return y + line_height - rect.y() + margins.bottom()


__all__ = ["FlowLayout"]
