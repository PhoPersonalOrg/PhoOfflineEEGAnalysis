"""Month / Week / Day header toggle, navigation, and week-grid selection."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pandas as pd
from PyQt5.QtCore import QDate, QEvent, QPointF, Qt
from PyQt5.QtGui import QImage, QMouseEvent, QPainter
from PyQt5.QtWidgets import QApplication

from phoofflineeeganalysis.analysis.UI.CustomCalendarWidget import CalendarDatasource, _format_overlay_start, paint_calendar_day_overlays
from phoofflineeeganalysis.offline_data_manager.ui.widgets.month_calendar import MonthCalendarPanel, format_day_title, format_week_title


def _utc_day(y: int, m: int, d: int) -> datetime:
    return datetime(y, m, d, 0, 0, 0, tzinfo=timezone.utc)


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _session_datasource() -> CalendarDatasource:
    rec = datetime(2026, 12, 16, 15, 55, tzinfo=timezone.utc)
    day = datetime(2026, 12, 16, tzinfo=timezone.utc)
    sessions = pd.DataFrame([{
        "name": "Epoc X",
        "recording_datetime": rec,
        "recording_day_date": day,
        "first_timestamp_dt": rec,
        "first_timestamp_rel": (15 * 3600 + 55 * 60) / 86400.0,
        "duration_rel": 0.04,
        "status": "computed",
    }])
    videos = pd.DataFrame([{
        "filename": "cam.mp4",
        "video_path": "cam.mp4",
        "category": "WebcamRecordings",
        "recording_datetime": rec,
        "recording_day_date": day,
        "duration_sec": 600,
        "first_timestamp_rel": 0.5,
        "duration_rel": 0.02,
    }])
    return CalendarDatasource(xdf_stream_infos_df=sessions, video_infos_df=videos)


def test_overlay_start_label_uses_12h() -> None:
    assert _format_overlay_start(SimpleNamespace(first_timestamp_dt=datetime(2026, 12, 16, 8, 55), first_timestamp_rel=0.1)) == "8:55a"
    assert _format_overlay_start(SimpleNamespace(first_timestamp_rel=(15 * 3600 + 55 * 60) / 86400.0)) == "3:55p"


def test_week_and_day_titles() -> None:
    assert format_week_title(QDate(2026, 12, 14), QDate(2026, 12, 20)) == "Dec 14 – 20, 2026"
    assert format_week_title(QDate(2026, 12, 28), QDate(2027, 1, 3)) == "Dec 28 – Jan 3, 2027"
    assert format_day_title(QDate(2026, 12, 16)) == "Wednesday, December 16, 2026"


def test_view_mode_toggle_changes_page_and_header() -> None:
    app = _app()
    panel = MonthCalendarPanel(datasource=_session_datasource())
    panel.calendar.setFirstDayOfWeek(Qt.Sunday)
    panel.set_selected_day(_utc_day(2026, 12, 16))
    app.processEvents()

    assert panel.view_mode() == "month"
    assert panel._stack.currentIndex() == 0
    assert panel.month_title_label.text() == datetime(2026, 12, 1).strftime("%B %Y")
    assert panel._view_buttons["month"].isChecked()

    panel._view_buttons["week"].click()
    assert panel.view_mode() == "week"
    assert panel._stack.currentIndex() == 1
    assert panel.timed_grid.mode == "week"
    assert panel.month_title_label.text() == "Dec 13 – 19, 2026"
    start, end = panel.visible_span()
    focus = panel.visible_focus_utc()
    assert start <= focus <= end
    assert (end - start).days == 6
    assert len(panel.selected_days_utc()) == 1

    panel._view_buttons["day"].click()
    assert panel.view_mode() == "day"
    assert panel._stack.currentIndex() == 1
    assert panel.timed_grid.mode == "day"
    assert panel.month_title_label.text() == "Wednesday, December 16, 2026"
    assert panel.visible_span() == (_utc_day(2026, 12, 16), _utc_day(2026, 12, 16))

    panel.set_view_mode("month")
    assert panel._stack.currentIndex() == 0
    assert panel.month_title_label.text() == datetime(2026, 12, 1).strftime("%B %Y")

    panel.deleteLater()
    app.processEvents()


def test_week_and_day_prev_next_move_focus() -> None:
    app = _app()
    panel = MonthCalendarPanel()
    panel.calendar.setFirstDayOfWeek(Qt.Monday)
    panel.set_selected_day(_utc_day(2026, 12, 16))
    panel.set_view_mode("week")
    assert panel.month_title_label.text() == "Dec 14 – 20, 2026"

    panel.btn_prev_month.click()
    assert panel.month_title_label.text() == "Dec 7 – 13, 2026"
    start, end = panel.visible_span()
    focus = panel.visible_focus_utc()
    assert start <= focus <= end
    assert focus == _utc_day(2026, 12, 9)
    assert (end - start).days == 6

    panel.btn_next_month.click()
    assert panel.month_title_label.text() == "Dec 14 – 20, 2026"
    assert panel.visible_focus_utc() == _utc_day(2026, 12, 16)

    panel.set_view_mode("day")
    assert panel.month_title_label.text() == "Wednesday, December 16, 2026"
    panel.btn_next_month.click()
    assert panel.month_title_label.text() == "Thursday, December 17, 2026"
    assert panel.visible_span() == (_utc_day(2026, 12, 17), _utc_day(2026, 12, 17))
    panel.btn_prev_month.click()
    assert panel.visible_focus_utc() == _utc_day(2026, 12, 16)

    panel.deleteLater()
    app.processEvents()


def test_week_grid_selection_signals_and_keeps_multi_select() -> None:
    app = _app()
    panel = MonthCalendarPanel(datasource=_session_datasource())
    panel.calendar.setFirstDayOfWeek(Qt.Sunday)
    d16 = _utc_day(2026, 12, 16)
    d14 = _utc_day(2026, 12, 14)
    panel.set_selected_days([d14, d16], primary=d16)
    panel.set_view_mode("week")
    assert [d.date() for d in panel.selected_days_utc()] == [d14.date(), d16.date()]

    received: list = []
    panel.daysSelected.connect(lambda days: received.append(list(days)))
    panel.timed_grid.resize(840, 600)
    target = QDate(2026, 12, 18)
    panel.timed_grid.apply_day_click(target, modifiers=Qt.NoModifier)
    app.processEvents()

    assert received
    assert [d.date() for d in received[-1]] == [datetime(2026, 12, 18).date()]
    assert panel.calendar.selectedDate() == target
    assert panel.selected_day_utc().date() == datetime(2026, 12, 18).date()

    panel.timed_grid.apply_day_click(QDate(2026, 12, 14), modifiers=Qt.ControlModifier)
    assert {d.date() for d in panel.selected_days_utc()} == {datetime(2026, 12, 18).date(), datetime(2026, 12, 14).date()}
    assert {d.date() for d in panel.timed_grid.selected_days_utc()} == {datetime(2026, 12, 18).date(), datetime(2026, 12, 14).date()}

    col0 = panel.timed_grid.visible_qdates()[0]
    event = QMouseEvent(QEvent.MouseButtonPress, QPointF(80, 80), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    panel.timed_grid.mousePressEvent(event)
    assert panel.timed_grid.primary_qdate() == col0
    assert panel.calendar.selectedDate() == col0

    image = QImage(panel.timed_grid.size(), QImage.Format_ARGB32_Premultiplied)
    image.fill(0)
    panel.timed_grid.render(image)
    assert not image.isNull()
    assert image.pixelColor(image.width() // 2, image.height() // 2).alpha() > 0

    panel.deleteLater()
    app.processEvents()


def test_day_overlay_paint_runs() -> None:
    app = _app()
    image = QImage(120, 200, QImage.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = QPainter(image)
    paint_calendar_day_overlays(painter, image.rect(), QDate(2026, 12, 16), _session_datasource(), show_video_overlay=True, show_time_labels=True)
    painter.end()
    assert image.pixelColor(20, 136).alpha() > 0
    del app
