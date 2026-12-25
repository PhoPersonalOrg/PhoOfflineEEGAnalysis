"""Month calendar workspace with EEG status bars, multimodal media strips, navigation header, and legend."""

from __future__ import annotations

import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Set, Tuple

from PyQt5.QtCore import QDate, QDateTime, QEvent, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QMouseEvent, QPen
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCalendarWidget,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from phoofflineeeganalysis.analysis.UI.CustomCalendarWidget import (
    CalendarDatasource,
    CustomDataDisplayingCalendar,
    _ensure_utc_day,
    paint_calendar_day_overlays,
)
from phoofflineeeganalysis.offline_data_manager.ui.design_tokens import DesignTokens
from phoofflineeeganalysis.offline_data_manager.ui.widgets.timed_calendar_grid import TimedCalendarGrid

_MONTH_ABBR = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MONTH_FULL = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
_WEEKDAY_FULL = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_VIEW_MODES = (("month", "Month"), ("week", "Week"), ("day", "Day"))


def _qdate_to_utc_day(qdate: QDate) -> datetime:
    return _ensure_utc_day(QDateTime(qdate).toPyDateTime().replace(tzinfo=timezone.utc))


def _datetime_to_qdate(day: datetime) -> QDate:
    return QDate(day.year, day.month, day.day)


def _inclusive_qdate_span(a: QDate, b: QDate) -> Set[QDate]:
    if a > b:
        a, b = b, a
    out: Set[QDate] = set()
    cur = QDate(a)
    while cur <= b:
        out.add(QDate(cur))
        cur = cur.addDays(1)
    ## END while cur <= b...

    return out


def format_week_title(start: QDate, end: QDate) -> str:
    """``Dec 14 – 20, 2026`` or ``Dec 28 – Jan 3, 2027``."""
    left = f"{_MONTH_ABBR[start.month() - 1]} {start.day()}"
    if start.month() == end.month() and start.year() == end.year():
        return f"{left} – {end.day()}, {end.year()}"
    right = f"{_MONTH_ABBR[end.month() - 1]} {end.day()}, {end.year()}"
    return f"{left} – {right}"


def format_day_title(day: QDate) -> str:
    """``Wednesday, December 16, 2026``."""
    weekday = _WEEKDAY_FULL[day.dayOfWeek() - 1]
    month = _MONTH_FULL[day.month() - 1]
    return f"{weekday}, {month} {day.day()}, {day.year()}"


class StyledMonthCalendar(CustomDataDisplayingCalendar):
    """Subclass of ``CustomDataDisplayingCalendar`` with multi-day Ctrl/Shift selection and DesignTokens borders."""

    daysSelectionChanged = pyqtSignal(list)  # sorted List[datetime] UTC midnights

    def __init__(self, datasource: Optional[CalendarDatasource] = None, parent: Optional[QWidget] = None, show_video_overlay: bool = True):
        super().__init__(datasource=datasource, parent=parent, show_video_overlay=show_video_overlay)
        DesignTokens.apply_dark_palette(self)
        self.setNavigationBarVisible(False)
        self.setVerticalHeaderFormat(QCalendarWidget.NoVerticalHeader)
        self.setGridVisible(True)
        today = self.selectedDate()
        self._selected_days: Set[QDate] = {QDate(today)}
        self._range_anchor: QDate = QDate(today)
        self._suppress_base_day_signal: bool = False
        # Cell clicks land on the internal QTableView, not on QCalendarWidget.mousePressEvent.
        self._pending_view_click_mods: Optional[Qt.KeyboardModifiers] = None
        self._pending_view_click_prev: Optional[QDate] = None
        # Replace base selectionChanged handler so we emit multi-day updates ourselves.
        try:
            self.selectionChanged.disconnect(self._on_selection_changed)
        except TypeError:
            pass
        self.selectionChanged.connect(self._on_styled_selection_changed)
        self._install_view_click_filters()
        # QCalendarWidget repaints every cell on each resize step. Keep at most ~30 paints/sec
        # while the splitter or window is moving, then draw the final size when the drag settles.
        self._resize_updates_paused = False
        self._last_resize_paint = 0.0
        self._resize_coalesce = QTimer(self)
        self._resize_coalesce.setSingleShot(True)
        self._resize_coalesce.timeout.connect(self._finish_resize_coalesce)


    def resizeEvent(self, event) -> None:
        # Before the window is shown, paint normally so previews and offscreen grabs stay filled.
        if not self.isVisible():
            super().resizeEvent(event)
            return
        now = time.monotonic()
        if (now - self._last_resize_paint) < 0.032:
            if not self._resize_updates_paused:
                self._resize_updates_paused = True
                self.setUpdatesEnabled(False)
            super().resizeEvent(event)
            self._resize_coalesce.start(32)
            return
        self._last_resize_paint = now
        self._resize_updates_paused = False
        self.setUpdatesEnabled(True)
        super().resizeEvent(event)


    def _finish_resize_coalesce(self) -> None:
        self._resize_updates_paused = False
        self.setUpdatesEnabled(True)
        self.update()


    def selected_days(self) -> List[QDate]:
        return sorted(self._selected_days, key=lambda d: d.toJulianDay())


    def selected_days_utc(self) -> List[datetime]:
        return [_qdate_to_utc_day(d) for d in self.selected_days()]


    def set_selected_days(self, days: Sequence[datetime], *, primary: Optional[datetime] = None, notify: bool = True) -> None:
        qdates = {_datetime_to_qdate(d) for d in days if isinstance(d, datetime)}
        if not qdates:
            qdates = {self.selectedDate()}
        self._selected_days = set(qdates)
        if primary is not None:
            primary_q = _datetime_to_qdate(primary)
        else:
            primary_q = max(self._selected_days, key=lambda d: d.toJulianDay())
        if primary_q not in self._selected_days:
            primary_q = next(iter(self.selected_days()))
        self._range_anchor = QDate(primary_q)
        self._suppress_base_day_signal = True
        try:
            self.setSelectedDate(primary_q)
        finally:
            self._suppress_base_day_signal = False
        self.updateCells()
        if notify:
            self._emit_days_selection_changed()


    def apply_day_click(self, clicked: QDate, modifiers: Qt.KeyboardModifiers = Qt.NoModifier) -> None:
        """Apply plain / Ctrl-toggle / Shift-range selection for *clicked* (used by mouse + tests)."""
        clicked = QDate(clicked)
        mods = modifiers
        if mods & Qt.ShiftModifier:
            self._selected_days = _inclusive_qdate_span(self._range_anchor, clicked)
        elif mods & Qt.ControlModifier:
            if clicked in self._selected_days:
                if len(self._selected_days) > 1:
                    self._selected_days.discard(clicked)
                # else keep the last day selected
            else:
                self._selected_days.add(clicked)
            self._range_anchor = QDate(clicked)
        else:
            self._selected_days = {clicked}
            self._range_anchor = QDate(clicked)
        if clicked not in self._selected_days:
            # Ensure QCalendarWidget focus day remains one of the selected days.
            keep = next(iter(self.selected_days()))
            self._suppress_base_day_signal = True
            try:
                self.setSelectedDate(keep)
            finally:
                self._suppress_base_day_signal = False
        else:
            self._suppress_base_day_signal = True
            try:
                self.setSelectedDate(clicked)
            finally:
                self._suppress_base_day_signal = False
        self.updateCells()
        self._emit_days_selection_changed()


    def _install_view_click_filters(self) -> None:
        """Listen on the internal calendar table viewport where day-cell clicks actually arrive."""
        for view in self.findChildren(QAbstractItemView):
            view.viewport().installEventFilter(self)
        ## END for view in self.findChildren(QAbstractItemView)...


    def eventFilter(self, obj, event) -> bool:
        # QCalendarWidget routes day clicks to an internal view; capture modifiers here.
        if event is not None and event.type() == QEvent.MouseButtonPress and isinstance(event, QMouseEvent) and event.button() == Qt.LeftButton:
            mods = event.modifiers()
            self._pending_view_click_mods = mods
            self._pending_view_click_prev = QDate(self.selectedDate())
            # Only Ctrl needs a deferred finish: same-day Ctrl+click does not emit selectionChanged.
            # Do NOT defer plain/Shift clicks — a premature finish would re-apply the old selectedDate
            # (often "today") before the view updates and jump the month page back.
            if mods & Qt.ControlModifier:
                QTimer.singleShot(0, self._finish_pending_ctrl_same_day_click)
        return super().eventFilter(obj, event)


    def _finish_pending_ctrl_same_day_click(self) -> None:
        mods = self._pending_view_click_mods
        prev = self._pending_view_click_prev
        self._pending_view_click_mods = None
        self._pending_view_click_prev = None
        if mods is None or not (mods & Qt.ControlModifier):
            return
        clicked = QDate(self.selectedDate())
        # selectionChanged already applied Ctrl-toggle when the focus day changed.
        if prev is not None and clicked != prev:
            return
        self.apply_day_click(clicked, modifiers=mods)


    def mousePressEvent(self, event) -> None:
        # Fallback if a press somehow hits the calendar frame instead of the inner view.
        if event is None or event.button() != Qt.LeftButton:
            super().mousePressEvent(event)
            return
        mods = event.modifiers()
        self._suppress_base_day_signal = True
        try:
            # Strip Ctrl/Shift so the base widget actually changes selectedDate to the clicked cell.
            if mods & (Qt.ControlModifier | Qt.ShiftModifier):
                plain = QMouseEvent(event.type(), event.localPos(), event.windowPos(), event.screenPos(), event.button(), event.buttons(), Qt.NoModifier)
                plain.setTimestamp(event.timestamp())
                super().mousePressEvent(plain)
            else:
                super().mousePressEvent(event)
        finally:
            self._suppress_base_day_signal = False
        self.apply_day_click(self.selectedDate(), modifiers=mods)


    def _on_styled_selection_changed(self) -> None:
        if self._suppress_base_day_signal:
            self.updateCells()
            return
        mods = self._pending_view_click_mods
        if mods is None:
            mods = QApplication.keyboardModifiers()
        # Clear pending so the deferred same-day finish does not double-apply after a date change.
        if self._pending_view_click_prev is not None and QDate(self.selectedDate()) != self._pending_view_click_prev:
            self._pending_view_click_mods = None
            self._pending_view_click_prev = None
        self.apply_day_click(self.selectedDate(), modifiers=mods)


    def _emit_days_selection_changed(self) -> None:
        days_utc = self.selected_days_utc()
        self.daysSelectionChanged.emit(days_utc)
        primary = _qdate_to_utc_day(self.selectedDate()) if days_utc else None
        # Keep legacy single-day signal for callers that still listen to daySelectionChanged.
        self.daySelectionChanged.emit(primary)


    def paintCell(self, painter, rect, date) -> None:
        painter.save()
        in_month = date.month() == self.monthShown() and date.year() == self.yearShown()
        painter.fillRect(rect, DesignTokens.calendar_cell_bg_qcolor(date in self._selected_days))
        if date.dayOfWeek() >= 6:
            day_color = QColor(DesignTokens.Colors.STATUS_DANGER)
        elif in_month:
            day_color = QColor(DesignTokens.Colors.TEXT_PRIMARY)
        else:
            day_color = QColor(DesignTokens.Colors.TEXT_SECONDARY)
        painter.setPen(day_color)
        painter.drawText(rect.adjusted(6, 3, -4, -3), int(Qt.AlignLeft | Qt.AlignTop), str(date.day()))
        painter.setPen(QPen(QColor(DesignTokens.Colors.BORDER_SUBTLE), 1.0))
        painter.drawRect(rect.adjusted(0, 0, -1, -1))
        painter.restore()
        paint_calendar_day_overlays(painter, rect, date, self.datasource, show_video_overlay=self.show_video_overlay, binge_font=self._binge_font, show_time_labels=False)
        if date in self._selected_days:
            painter.save()
            pen = QPen(DesignTokens.calendar_selection_border_qcolor(), 2.0)
            painter.setPen(pen)
            inset = QRectF(rect.left() + 1.0, rect.top() + 1.0, max(2.0, rect.width() - 2.0), max(2.0, rect.height() - 2.0))
            painter.drawRect(inset)
            painter.restore()


class MonthCalendarPanel(QFrame):
    """Center workspace hosting month navigation, status/modality legend strip, and ``StyledMonthCalendar``."""

    daySelected = pyqtSignal(object)  # datetime UTC midnight or None (primary/clicked day)
    daysSelected = pyqtSignal(list)  # sorted List[datetime] UTC midnights

    def __init__(self, datasource: Optional[CalendarDatasource] = None, parent: Optional[QWidget] = None, show_media_overlay: bool = True):
        super().__init__(parent=parent)
        self.setObjectName("MonthCalendarPanel")
        self.setAttribute(Qt.WA_StyledBackground, True)

        root = QVBoxLayout(self)
        root.setContentsMargins(DesignTokens.Spacing.MD, DesignTokens.Spacing.MD, DesignTokens.Spacing.MD, DesignTokens.Spacing.MD)
        root.setSpacing(DesignTokens.Spacing.SM)

        nav_row = QHBoxLayout()
        nav_row.setSpacing(DesignTokens.Spacing.SM)

        self.month_title_label = QLabel("", self)
        self.month_title_label.setObjectName("PanelTitle")
        nav_row.addWidget(self.month_title_label)

        self._view_mode = "month"
        self._view_group = QButtonGroup(self)
        self._view_group.setExclusive(True)
        self._view_buttons = {}
        for mode_key, mode_title in _VIEW_MODES:
            btn = QPushButton(mode_title, self)
            btn.setObjectName("TabFilterButton")
            btn.setCheckable(True)
            btn.setChecked(mode_key == "month")
            btn.clicked.connect(lambda _checked=False, key=mode_key: self.set_view_mode(key))
            self._view_group.addButton(btn)
            self._view_buttons[mode_key] = btn
            nav_row.addWidget(btn)
        ## END for mode_key, mode_title in _VIEW_MODES...

        nav_row.addStretch(1)

        self.btn_prev_month = QPushButton("< Prev", self)
        self.btn_prev_month.clicked.connect(self._on_prev_month)
        nav_row.addWidget(self.btn_prev_month)

        self.btn_today = QPushButton("Today", self)
        self.btn_today.clicked.connect(self._on_today)
        nav_row.addWidget(self.btn_today)

        self.btn_next_month = QPushButton("Next >", self)
        self.btn_next_month.clicked.connect(self._on_next_month)
        nav_row.addWidget(self.btn_next_month)
        root.addLayout(nav_row)

        root.addWidget(self._build_legend_bar())

        self.calendar = StyledMonthCalendar(datasource=datasource, parent=self, show_video_overlay=show_media_overlay)
        self.timed_grid = TimedCalendarGrid(datasource=datasource, parent=self, show_video_overlay=show_media_overlay, mode="week")
        self._anchor = QDate(self.calendar.selectedDate())
        self.timed_grid.set_anchor(self._anchor)
        self.timed_grid.set_first_day_of_week(self.calendar.firstDayOfWeek())
        self.timed_grid.set_selected_days(self.calendar.selected_days_utc(), primary=self.calendar.selected_days_utc()[-1] if self.calendar.selected_days_utc() else None, notify=False)

        self._stack = QStackedWidget(self)
        self._stack.addWidget(self.calendar)
        self._stack.addWidget(self.timed_grid)
        self._stack.setCurrentIndex(0)

        self.calendar.daySelectionChanged.connect(self.daySelected.emit)
        self.calendar.daysSelectionChanged.connect(self._on_calendar_days_selected)
        self.calendar.currentPageChanged.connect(self._on_page_changed)
        self.timed_grid.daysSelectionChanged.connect(self._on_grid_days_selected)
        self.timed_grid.daySelectionChanged.connect(self.daySelected.emit)
        root.addWidget(self._stack, stretch=1)

        self._refresh_header()


    def _build_legend_bar(self) -> QFrame:
        bar = QFrame(self)
        bar.setObjectName("SectionCard")
        bar.setAttribute(Qt.WA_StyledBackground, True)
        row = QHBoxLayout(bar)
        row.setContentsMargins(DesignTokens.Spacing.MD, 3, DesignTokens.Spacing.MD, 3)
        row.setSpacing(DesignTokens.Spacing.MD)

        status_items: Tuple[Tuple[str, str], ...] = (
            ("Discovered", DesignTokens.session_status_hex("discovered")),
            ("Computing", DesignTokens.session_status_hex("computing")),
            ("Partial", DesignTokens.session_status_hex("partial")),
            ("Computed", DesignTokens.session_status_hex("computed")),
            ("Exported", DesignTokens.session_status_hex("exported")),
            ("Failed", DesignTokens.session_status_hex("failed")),
        )
        media_items: Tuple[Tuple[str, str], ...] = (
            ("Eye", DesignTokens.modality_hex("EyeRecordings")),
            ("Webcam", DesignTokens.modality_hex("WebcamRecordings")),
            ("Screen", DesignTokens.modality_hex("ScreenRecordings")),
            ("Screenshot", DesignTokens.modality_hex("Screenshots")),
            ("Audio", DesignTokens.modality_hex("AudioRecordings")),
            ("Interaction", DesignTokens.modality_hex("InteractionEvents")),
            ("Binge", "#c4305c"),
        )

        eeg_lbl = QLabel("EEG:", bar)
        eeg_lbl.setObjectName("MutedLabel")
        row.addWidget(eeg_lbl)

        for label_txt, hex_col in status_items:
            row.addLayout(self._legend_chip(bar, label_txt, hex_col))
        ## END for label_txt, hex_col in status_items...

        sep = QLabel("|  Media:", bar)
        sep.setObjectName("MutedLabel")
        row.addWidget(sep)

        for label_txt, hex_col in media_items:
            row.addLayout(self._legend_chip(bar, label_txt, hex_col))
        ## END for label_txt, hex_col in media_items...

        row.addStretch(1)
        return bar


    @staticmethod
    def _legend_chip(parent: QWidget, text: str, hex_col: str) -> QHBoxLayout:
        hbox = QHBoxLayout()
        hbox.setContentsMargins(0, 0, 0, 0)
        hbox.setSpacing(4)
        swatch = QFrame(parent)
        swatch.setFixedSize(9, 9)
        swatch.setStyleSheet(DesignTokens.swatch_qss(hex_col, radius=2))
        lbl = QLabel(text, parent)
        lbl.setObjectName("MutedLabel")
        hbox.addWidget(swatch)
        hbox.addWidget(lbl)
        return hbox


    def view_mode(self) -> str:
        return self._view_mode


    def set_view_mode(self, mode: str) -> None:
        mode = str(mode)
        if mode not in ("month", "week", "day"):
            return
        btn = self._view_buttons.get(mode)
        if btn is not None and not btn.isChecked():
            btn.setChecked(True)
        changing = mode != self._view_mode
        self._view_mode = mode
        if mode == "month":
            self._stack.setCurrentIndex(0)
            if changing:
                focus = QDate(self.calendar.selectedDate())
                self._anchor = focus
                self.calendar.setCurrentPage(focus.year(), focus.month())
        else:
            if changing:
                self._anchor = QDate(self.calendar.selectedDate())
            self.timed_grid.set_first_day_of_week(self.calendar.firstDayOfWeek())
            self.timed_grid.set_mode(mode)
            self.timed_grid.set_anchor(self._anchor)
            self._stack.setCurrentIndex(1)
        self._refresh_header()


    def visible_focus_utc(self) -> datetime:
        """Day the Week/Day page is anchored on. Month mode reports the primary selected day."""
        if self._view_mode == "month":
            return self.selected_day_utc()
        return _qdate_to_utc_day(self._anchor)


    def visible_span(self) -> Tuple[datetime, datetime]:
        """Inclusive UTC midnights covered by the current page (month, week, or day)."""
        if self._view_mode == "month":
            year = self.calendar.yearShown()
            month = self.calendar.monthShown()
            start = datetime(year, month, 1, tzinfo=timezone.utc)
            if month == 12:
                end = datetime(year + 1, 1, 1, tzinfo=timezone.utc) - timedelta(days=1)
            else:
                end = datetime(year, month + 1, 1, tzinfo=timezone.utc) - timedelta(days=1)
            return start, end
        days = self.timed_grid.visible_qdates()
        return _qdate_to_utc_day(days[0]), _qdate_to_utc_day(days[-1])


    def _on_prev_month(self) -> None:
        self._step_page(-1)


    def _on_next_month(self) -> None:
        self._step_page(1)


    def _step_page(self, direction: int) -> None:
        if self._view_mode == "month":
            if direction < 0:
                self.calendar.showPreviousMonth()
            else:
                self.calendar.showNextMonth()
            self._refresh_header()
            return
        step_days = 7 if self._view_mode == "week" else 1
        self._anchor = self._anchor.addDays(step_days * direction)
        self.timed_grid.set_anchor(self._anchor)
        self._refresh_header()


    def _on_today(self) -> None:
        today = QDate.currentDate()
        self.set_selected_days([_qdate_to_utc_day(today)])


    def _on_page_changed(self, _year: int, _month: int) -> None:
        self._refresh_header()


    def _refresh_header(self) -> None:
        self._refresh_month_header()


    def _refresh_month_header(self) -> None:
        if self._view_mode == "week":
            days = self.timed_grid.visible_qdates()
            self.month_title_label.setText(format_week_title(days[0], days[-1]))
            return
        if self._view_mode == "day":
            self.month_title_label.setText(format_day_title(self._anchor))
            return
        year = self.calendar.yearShown()
        month = self.calendar.monthShown()
        dt = datetime(year, month, 1)
        self.month_title_label.setText(dt.strftime("%B %Y"))


    def _on_calendar_days_selected(self, days: list) -> None:
        if days:
            primary = _qdate_to_utc_day(self.calendar.selectedDate())
            self.timed_grid.set_selected_days(days, primary=primary, notify=False)
        self.daysSelected.emit(list(days))


    def _on_grid_days_selected(self, days: list) -> None:
        if days:
            primary = _qdate_to_utc_day(self.timed_grid.primary_qdate())
            self.calendar.set_selected_days(days, primary=primary, notify=False)
        self.daysSelected.emit(list(days))


    def selected_day_utc(self) -> datetime:
        return _qdate_to_utc_day(self.calendar.selectedDate())


    def selected_days_utc(self) -> List[datetime]:
        return self.calendar.selected_days_utc()


    def set_selected_day(self, day: datetime) -> None:
        self.set_selected_days([day], primary=day)


    def set_selected_days(self, days: Sequence[datetime], *, primary: Optional[datetime] = None) -> None:
        self.calendar.set_selected_days(days, primary=primary)
        if days:
            focus = primary if primary is not None else max(days, key=lambda d: d.timestamp() if d.tzinfo else d.replace(tzinfo=timezone.utc).timestamp())
            self._anchor = _datetime_to_qdate(focus)
            self.timed_grid.set_anchor(self._anchor)
            self.calendar.setCurrentPage(focus.year, focus.month)
        self._refresh_header()


    def set_datasource(self, datasource: CalendarDatasource) -> None:
        self.calendar.set_datasource(datasource)
        self.timed_grid.set_datasource(datasource)


    def set_show_media_overlay(self, enabled: bool) -> None:
        self.calendar.set_show_video_overlay(enabled)
        self.timed_grid.set_show_video_overlay(enabled)


def create_preview_month_calendar() -> MonthCalendarPanel:
    from phoofflineeeganalysis.offline_data_manager.ui.sample_data import SAMPLE_ANCHOR_DAY, build_populated_sample_service

    tmp_root = Path(tempfile.mkdtemp(prefix="pho_odm_cal_preview_"))
    svc = build_populated_sample_service(tmp_root)
    payload = svc.calendar_payload()
    panel = MonthCalendarPanel(datasource=payload["datasource"])
    panel.setStyleSheet(DesignTokens.app_stylesheet())
    panel.set_selected_day(SAMPLE_ANCHOR_DAY)
    panel.resize(780, 560)
    return panel


if __name__ == "__main__":
    app = QApplication.instance() or QApplication(sys.argv)
    preview = create_preview_month_calendar()
    preview.show()
    sys.exit(app.exec_())
