"""Week and day hour-grid for the offline calendar (same overlays as the month cells)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional, Sequence, Set, Tuple

from PyQt5.QtCore import QDate, QPoint, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainter, QPen
from PyQt5.QtWidgets import QWidget

from phopylslhelper.datetime_helpers import format_time_of_day_12h
from phoofflineeeganalysis.analysis.UI.CustomCalendarWidget import (
    CalendarDatasource,
    _ensure_utc_day,
    paint_calendar_day_overlays,
)
from phoofflineeeganalysis.offline_data_manager.ui.design_tokens import DesignTokens

_GUTTER_W = 46.0
_HEADER_H = 36.0
_WEEKDAY_ABBR = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _qdate_to_utc_day(qdate: QDate) -> datetime:
    return _ensure_utc_day(datetime(qdate.year(), qdate.month(), qdate.day(), tzinfo=timezone.utc))


def _datetime_to_qdate(day: datetime) -> QDate:
    return QDate(day.year, day.month, day.day)


def inclusive_qdate_span(a: QDate, b: QDate) -> Set[QDate]:
    if a > b:
        a, b = b, a
    out: Set[QDate] = set()
    cur = QDate(a)
    while cur <= b:
        out.add(QDate(cur))
        cur = cur.addDays(1)
    ## END while cur <= b...

    return out


def apply_qdate_selection(selected: Set[QDate], anchor: QDate, clicked: QDate, modifiers: Qt.KeyboardModifiers) -> Tuple[Set[QDate], QDate, QDate]:
    """Plain replaces, Ctrl toggles, Shift extends. Returns (selected, anchor, primary)."""
    clicked = QDate(clicked)
    selected = set(selected)
    if modifiers & Qt.ShiftModifier:
        selected = inclusive_qdate_span(anchor, clicked)
    elif modifiers & Qt.ControlModifier:
        if clicked in selected:
            if len(selected) > 1:
                selected.discard(clicked)
        else:
            selected.add(clicked)
        anchor = QDate(clicked)
    else:
        selected = {QDate(clicked)}
        anchor = QDate(clicked)
    if clicked in selected:
        primary = QDate(clicked)
    else:
        primary = min(selected, key=lambda d: d.toJulianDay())
    return selected, QDate(anchor), primary


class TimedCalendarGrid(QWidget):
    """Google Calendar-style week (7 columns) or day (1 column) canvas with a 12-hour gutter."""

    daySelectionChanged = pyqtSignal(object)  # datetime UTC midnight or None
    daysSelectionChanged = pyqtSignal(list)  # sorted List[datetime] UTC midnights

    def __init__(self, datasource: Optional[CalendarDatasource] = None, parent: Optional[QWidget] = None, show_video_overlay: bool = True, mode: str = "week"):
        super().__init__(parent=parent)
        self.setObjectName("TimedCalendarGrid")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setMouseTracking(False)
        self._datasource = datasource
        self._show_video_overlay = bool(show_video_overlay)
        self._mode = mode if mode in ("week", "day") else "week"
        self._anchor = QDate.currentDate()
        self._first_dow = int(Qt.Sunday)
        today = QDate.currentDate()
        self._selected_days: Set[QDate] = {QDate(today)}
        self._range_anchor = QDate(today)
        self._primary = QDate(today)
        self._binge_font = QFont()
        self._binge_font.setPointSize(7)
        self._binge_font.setBold(True)
        self._header_font = DesignTokens.ui_font(DesignTokens.Fonts.SIZE_CAPTION, bold=True)
        self._hour_font = DesignTokens.ui_font(8)
        self.setMinimumHeight(280)


    @property
    def mode(self) -> str:
        return self._mode


    def set_mode(self, mode: str) -> None:
        if mode not in ("week", "day"):
            return
        self._mode = mode
        self.update()


    def set_anchor(self, day: QDate) -> None:
        self._anchor = QDate(day)
        self.update()


    def anchor_qdate(self) -> QDate:
        return QDate(self._anchor)


    def set_first_day_of_week(self, dow) -> None:
        self._first_dow = int(dow)
        self.update()


    def set_datasource(self, datasource: CalendarDatasource) -> None:
        self._datasource = datasource
        self.update()


    def set_show_video_overlay(self, enabled: bool) -> None:
        self._show_video_overlay = bool(enabled)
        self.update()


    def visible_qdates(self) -> List[QDate]:
        if self._mode == "day":
            return [QDate(self._anchor)]
        delta = (self._anchor.dayOfWeek() - self._first_dow) % 7
        start = self._anchor.addDays(-int(delta))
        return [start.addDays(i) for i in range(7)]


    def primary_qdate(self) -> QDate:
        return QDate(self._primary)


    def selected_qdates(self) -> List[QDate]:
        return sorted(self._selected_days, key=lambda d: d.toJulianDay())


    def selected_days_utc(self) -> List[datetime]:
        return [_qdate_to_utc_day(d) for d in self.selected_qdates()]


    def set_selected_days(self, days: Sequence[datetime], *, primary: Optional[datetime] = None, notify: bool = True) -> None:
        qdates = {_datetime_to_qdate(d) for d in days if isinstance(d, datetime)}
        if not qdates:
            qdates = {QDate(self._anchor)}
        self._selected_days = set(qdates)
        if primary is not None:
            primary_q = _datetime_to_qdate(primary)
        else:
            primary_q = max(self._selected_days, key=lambda d: d.toJulianDay())
        if primary_q not in self._selected_days:
            primary_q = self.selected_qdates()[0]
        self._primary = QDate(primary_q)
        self._range_anchor = QDate(primary_q)
        self.update()
        if notify:
            self._emit_selection()


    def apply_day_click(self, clicked: QDate, modifiers: Qt.KeyboardModifiers = Qt.NoModifier) -> None:
        self._selected_days, self._range_anchor, self._primary = apply_qdate_selection(self._selected_days, self._range_anchor, clicked, modifiers)
        self.update()
        self._emit_selection()


    def mousePressEvent(self, event) -> None:
        if event is None or event.button() != Qt.LeftButton:
            super().mousePressEvent(event)
            return
        clicked = self._day_at(event.pos())
        if clicked is None:
            super().mousePressEvent(event)
            return
        self.apply_day_click(clicked, modifiers=event.modifiers())


    def sizeHint(self) -> QSize:
        return QSize(780, 640)


    def paintEvent(self, event) -> None:
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        try:
            self._paint_grid(painter)
        finally:
            painter.end()


    def _emit_selection(self) -> None:
        days_utc = self.selected_days_utc()
        self.daysSelectionChanged.emit(days_utc)
        primary = _qdate_to_utc_day(self._primary) if days_utc else None
        self.daySelectionChanged.emit(primary)


    def _column_layout(self) -> List[Tuple[QDate, QRectF, QRectF]]:
        days = self.visible_qdates()
        n = max(1, len(days))
        width = max(1.0, float(self.width()))
        height = max(1.0, float(self.height()))
        body_h = max(1.0, height - _HEADER_H)
        col_w = max(1.0, (width - _GUTTER_W) / float(n))
        columns: List[Tuple[QDate, QRectF, QRectF]] = []
        for i, day in enumerate(days):
            left = _GUTTER_W + (i * col_w)
            header = QRectF(left, 0.0, col_w, _HEADER_H)
            body = QRectF(left, _HEADER_H, col_w, body_h)
            columns.append((day, header, body))
        ## END for i, day in enumerate(days)...

        return columns


    def _day_at(self, pos: QPoint) -> Optional[QDate]:
        if pos.x() < int(_GUTTER_W):
            return None
        x = float(pos.x())
        y = float(pos.y())
        for day, header, body in self._column_layout():
            if header.contains(x, y) or body.contains(x, y):
                return day
        ## END for day, header, body in self._column_layout()...

        return None


    def _paint_grid(self, painter: QPainter) -> None:
        bounds = QRectF(0.0, 0.0, float(self.width()), float(self.height()))
        painter.fillRect(bounds, QColor(DesignTokens.Colors.BG_PANEL))
        columns = self._column_layout()
        if not columns:
            return
        today = QDate.currentDate()
        body_top = columns[0][2].top()
        body_h = columns[0][2].height()
        gutter = QRectF(0.0, body_top, _GUTTER_W, body_h)
        painter.fillRect(gutter, QColor(DesignTokens.Colors.BG_PANEL_ALT))
        for day, header, body in columns:
            if day == today:
                painter.fillRect(header, QColor(DesignTokens.Colors.BG_ELEVATED))
                painter.fillRect(body, QColor(DesignTokens.Colors.BG_PANEL_ALT))
        ## END for day, header, body in columns...

        hour_pen = QPen(QColor(DesignTokens.Colors.BORDER_SUBTLE))
        hour_pen.setWidthF(1.0)
        noon_pen = QPen(QColor(DesignTokens.Colors.BORDER_STRONG))
        noon_pen.setWidthF(1.0)
        painter.setFont(self._hour_font)
        painter.setPen(QColor(DesignTokens.Colors.TEXT_MUTED))
        step = 1 if body_h >= (24.0 * 11.0) else 2
        for hour in range(0, 24, step):
            y = body_top + (hour / 24.0) * body_h
            painter.setPen(noon_pen if hour == 12 else hour_pen)
            painter.drawLine(QPoint(int(_GUTTER_W), int(y)), QPoint(int(bounds.right()), int(y)))
            label = format_time_of_day_12h(datetime(2000, 1, 1, hour, 0)).replace(":00", "")
            painter.setPen(QColor(DesignTokens.Colors.TEXT_MUTED))
            text_rect = QRectF(2.0, y - 14.0, _GUTTER_W - 6.0, 14.0)
            painter.drawText(text_rect, int(Qt.AlignRight | Qt.AlignVCenter), label)
        ## END for hour in range(0, 24, step)...

        col_pen = QPen(QColor(DesignTokens.Colors.BORDER_SUBTLE))
        for day, header, body in columns:
            is_today = day == today
            is_selected = day in self._selected_days
            weekday = _WEEKDAY_ABBR[day.dayOfWeek() - 1]
            painter.setFont(self._header_font)
            painter.setPen(QColor(DesignTokens.Colors.BORDER_FOCUS if is_today else DesignTokens.Colors.TEXT_PRIMARY))
            painter.drawText(header, int(Qt.AlignCenter), f"{weekday} {day.day()}")
            painter.setPen(col_pen)
            painter.drawLine(QPoint(int(header.left()), int(header.top())), QPoint(int(header.left()), int(body.bottom())))
            paint_calendar_day_overlays(
                painter,
                body,
                day,
                self._datasource,
                show_video_overlay=self._show_video_overlay,
                binge_font=self._binge_font,
                show_time_labels=body.width() >= 88.0,
            )
            if is_selected:
                painter.setPen(QPen(DesignTokens.calendar_selection_border_qcolor(), 2.0))
                painter.setBrush(Qt.NoBrush)
                painter.drawRect(QRectF(header.left() + 1.0, header.top() + 1.0, max(2.0, header.width() - 2.0), max(2.0, header.height() + body.height() - 2.0)))
        ## END for day, header, body in columns...

        painter.setPen(QPen(QColor(DesignTokens.Colors.BORDER_SUBTLE)))
        painter.drawLine(QPoint(0, int(_HEADER_H)), QPoint(int(bounds.right()), int(_HEADER_H)))
