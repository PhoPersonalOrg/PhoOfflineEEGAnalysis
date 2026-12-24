"""Composable Manager Home subwidgets."""

from __future__ import annotations

from phoofflineeeganalysis.offline_data_manager.ui.widgets.day_detail import DayDetailPanel, DayRecordRowWidget
from phoofflineeeganalysis.offline_data_manager.ui.widgets.flow_layout import FlowLayout
from phoofflineeeganalysis.offline_data_manager.ui.widgets.job_log_dock import JobLogPanel
from phoofflineeeganalysis.offline_data_manager.ui.widgets.left_rail import LeftRailPanel
from phoofflineeeganalysis.offline_data_manager.ui.widgets.month_calendar import MonthCalendarPanel, StyledMonthCalendar
from phoofflineeeganalysis.offline_data_manager.ui.widgets.path_line_edit import PathLineEdit
from phoofflineeeganalysis.offline_data_manager.ui.widgets.timed_calendar_grid import TimedCalendarGrid
from phoofflineeeganalysis.offline_data_manager.ui.widgets.toolbar import ManagerToolBar

__all__ = [
    "DayDetailPanel",
    "DayRecordRowWidget",
    "FlowLayout",
    "JobLogPanel",
    "LeftRailPanel",
    "ManagerToolBar",
    "MonthCalendarPanel",
    "PathLineEdit",
    "StyledMonthCalendar",
    "TimedCalendarGrid",
]
