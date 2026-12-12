"""Unit tests for multi-day calendar selection and Day Detail multi-day header/actions."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QDate, Qt
from PyQt5.QtWidgets import QApplication

from phoofflineeeganalysis.offline_data_manager.ui.main_window import PhoOfflineDataManagerWindow
from phoofflineeeganalysis.offline_data_manager.ui.sample_data import SAMPLE_ANCHOR_DAY, build_populated_sample_service
from phoofflineeeganalysis.offline_data_manager.ui.widgets.day_detail import DayDetailPanel
from phoofflineeeganalysis.offline_data_manager.ui.widgets.month_calendar import StyledMonthCalendar, _inclusive_qdate_span


def _utc_day(y: int, m: int, d: int) -> datetime:
    return datetime(y, m, d, 0, 0, 0, tzinfo=timezone.utc)


def test_inclusive_qdate_span_and_ctrl_shift_plain_selection() -> None:
    app = QApplication.instance() or QApplication([])
    cal = StyledMonthCalendar()
    d12 = QDate(2026, 11, 12)
    d13 = QDate(2026, 11, 13)
    d14 = QDate(2026, 11, 14)
    d18 = QDate(2026, 11, 18)

    span = _inclusive_qdate_span(d12, d14)
    assert span == {d12, d13, d14}
    assert _inclusive_qdate_span(d14, d12) == span

    cal.set_selected_days([_utc_day(2026, 11, 12)])
    assert cal.selected_days() == [d12]

    # Plain LMB replaces
    cal.apply_day_click(d18, modifiers=Qt.NoModifier)
    assert cal.selected_days() == [d18]
    assert cal._range_anchor == d18

    # Ctrl+LMB toggles additional day in
    cal.apply_day_click(d12, modifiers=Qt.ControlModifier)
    assert set(cal.selected_days()) == {d18, d12}
    assert cal._range_anchor == d12

    # Ctrl+LMB toggles one out
    cal.apply_day_click(d18, modifiers=Qt.ControlModifier)
    assert cal.selected_days() == [d12]

    # Ctrl toggle of last remaining day keeps it
    cal.apply_day_click(d12, modifiers=Qt.ControlModifier)
    assert cal.selected_days() == [d12]

    # Shift+LMB range from anchor
    cal.apply_day_click(d14, modifiers=Qt.ShiftModifier)
    assert cal.selected_days() == [d12, d13, d14]

    # Cross-month span allowed
    cal.apply_day_click(QDate(2026, 11, 30), modifiers=Qt.NoModifier)
    cal.apply_day_click(QDate(2026, 12, 2), modifiers=Qt.ShiftModifier)
    assert cal.selected_days() == [QDate(2026, 11, 30), QDate(2026, 12, 1), QDate(2026, 12, 2)]

    cal.deleteLater()
    app.processEvents()


def test_plain_click_deferred_finish_does_not_jump_to_today() -> None:
    """Regression: deferred plain-click finish must not re-apply the old day (jumps month to today)."""
    app = QApplication.instance() or QApplication([])
    cal = StyledMonthCalendar()
    today = QDate.currentDate()
    past = QDate(today.year() - 1, 6, 15)
    cal.set_selected_days([_utc_day(today.year(), today.month(), today.day())])
    cal.setCurrentPage(past.year(), past.month())
    app.processEvents()

    # Simulate the race: pending plain click still pointing at today while page shows a past month.
    cal._pending_view_click_mods = Qt.NoModifier
    cal._pending_view_click_prev = today
    # Old buggy finish would call apply_day_click(today) here; ensure Ctrl-only finish is a no-op for plain.
    cal._finish_pending_ctrl_same_day_click()
    assert cal.yearShown() == past.year()
    assert cal.monthShown() == past.month()

    # Real plain selection of the past day via selectionChanged path.
    cal._pending_view_click_mods = Qt.NoModifier
    cal._pending_view_click_prev = today
    cal._suppress_base_day_signal = True
    try:
        cal.setSelectedDate(past)
    finally:
        cal._suppress_base_day_signal = False
    cal._on_styled_selection_changed()
    assert cal.selected_days() == [past]
    assert cal.yearShown() == past.year()
    assert cal.monthShown() == past.month()

    cal.deleteLater()
    app.processEvents()


def test_styled_calendar_selection_changed_honors_ctrl_modifier() -> None:
    """Regression: day-cell clicks hit the inner view; multi-select must run from selectionChanged + modifiers."""
    app = QApplication.instance() or QApplication([])
    cal = StyledMonthCalendar()
    d12 = QDate(2026, 11, 12)
    d18 = QDate(2026, 11, 18)
    cal.set_selected_days([_utc_day(2026, 11, 12)])
    assert cal.selected_days() == [d12]

    # Simulate inner-view Ctrl+LMB that changes the focused day (eventFilter + selectionChanged path).
    cal._pending_view_click_mods = Qt.ControlModifier
    cal._pending_view_click_prev = d12
    cal._suppress_base_day_signal = True
    try:
        cal.setSelectedDate(d18)
    finally:
        cal._suppress_base_day_signal = False
    cal._on_styled_selection_changed()
    assert set(cal.selected_days()) == {d12, d18}

    # Simulate Shift+LMB range from anchor (last Ctrl click sets anchor to d18 in apply_day_click).
    cal._pending_view_click_mods = Qt.ShiftModifier
    cal._pending_view_click_prev = d18
    cal._suppress_base_day_signal = True
    try:
        cal.setSelectedDate(QDate(2026, 11, 20))
    finally:
        cal._suppress_base_day_signal = False
    cal._on_styled_selection_changed()
    assert cal.selected_days() == [QDate(2026, 11, 18), QDate(2026, 11, 19), QDate(2026, 11, 20)]

    cal.deleteLater()
    app.processEvents()


def test_month_calendar_panel_days_selected_signal() -> None:
    app = QApplication.instance() or QApplication([])
    from phoofflineeeganalysis.offline_data_manager.ui.widgets.month_calendar import MonthCalendarPanel

    panel = MonthCalendarPanel()
    received: list = []
    panel.daysSelected.connect(lambda days: received.append(list(days)))
    days = [_utc_day(2026, 11, 10), _utc_day(2026, 11, 12)]
    panel.set_selected_days(days, primary=days[-1])
    app.processEvents()
    assert received
    assert [d.date() for d in received[-1]] == [d.date() for d in days]
    assert len(panel.selected_days_utc()) == 2
    assert panel.selected_day_utc().date() == days[-1].date()
    panel.deleteLater()
    app.processEvents()


def test_day_detail_multi_day_header_and_open_days_label() -> None:
    app = QApplication.instance() or QApplication([])
    panel = DayDetailPanel()
    d1 = _utc_day(2026, 11, 12)
    d2 = _utc_day(2026, 11, 13)
    d4 = _utc_day(2026, 11, 15)
    records = [
        {"kind": "session", "filename": "a.xdf", "path": "a.xdf", "xdf_path": "a.xdf", "status": "discovered"},
        {"kind": "session", "filename": "b.xdf", "path": "b.xdf", "xdf_path": "b.xdf", "status": "computed"},
        {"kind": "video", "filename": "c.mkv", "path": "c.mkv", "video_path": "c.mkv", "category": "WebcamRecordings"},
    ]

    panel.set_day_records(day=d1, records=records[:1])
    assert panel.day_header_label.text() == "2026-11-12 — 1 session(s), 0 media"
    assert panel.btn_open_day_timeline.text().startswith("Open Day")

    panel.set_day_records(days=[d1, d2], records=records)
    assert "2026-11-12 → 2026-11-13 (2 days)" in panel.day_header_label.text()
    assert "2 session(s), 1 media" in panel.day_header_label.text()
    assert panel.btn_open_day_timeline.text() == "Open Days (2)"
    assert len(panel.compute_target_eeg_records()) == 2

    panel.set_day_records(days=[d1, d4], records=records)
    assert panel.day_header_label.text().startswith("2 days selected —")
    assert "Open Days" in panel.btn_open_day_timeline.text()

    panel.deleteLater()
    app.processEvents()


def test_main_window_multi_day_selection_loads_union(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    svc = build_populated_sample_service(tmp_path)
    win = PhoOfflineDataManagerWindow(service=svc, auto_select_latest_day=False)
    day_a = SAMPLE_ANCHOR_DAY  # 2026-11-12
    day_b = day_a - timedelta(days=2)  # 2026-11-10
    win.calendar_panel.set_selected_days([day_b, day_a], primary=day_a)
    win._on_days_selected([day_b, day_a])
    app.processEvents()

    header = win.day_detail_panel.day_header_label.text()
    # Explicit two-day set (Nov 10 + Nov 12) is sparse, not a filled Shift range.
    assert "2 days selected" in header
    assert "3 session(s)" in header
    eeg = win.day_detail_panel.day_eeg_records()
    assert len(eeg) == 3  # 1 on Nov 10 + 2 on Nov 12
    assert win.day_detail_panel.btn_open_day_timeline.text() == "Open Days (3)"
    assert len(win.day_detail_panel.compute_target_eeg_records()) == 3

    win.close()
    app.processEvents()
