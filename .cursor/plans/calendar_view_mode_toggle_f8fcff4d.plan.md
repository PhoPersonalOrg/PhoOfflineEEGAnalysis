---
name: Calendar view mode toggle
overview: Add Month / Week / Day segmented controls to the PODM month calendar header. Month keeps the existing QCalendarWidget grid; Week and Day switch to a Google Calendar-style hour grid that paints the same EEG/media/binge overlays at higher vertical resolution, with Prev/Next stepping by the active unit.
todos:
  - id: extract-paint
    content: Extract paint_calendar_day_overlays from CustomDataDisplayingCalendar.paintCell and keep month cells calling it
    status: completed
  - id: timed-grid
    content: Add TimedCalendarGrid (week=7 cols, day=1 col, 12h gutter, shared overlays + selection)
    status: completed
  - id: header-toggle
    content: Add Month/Week/Day segmented buttons, stacked host, mode-aware title and Prev/Next/Today in MonthCalendarPanel
    status: completed
  - id: wire-sync
    content: Fan out datasource, media overlay, and selected days to both views; keep Day Detail signals working
    status: completed
  - id: tests
    content: Add offscreen tests for view-mode toggle, week/day navigation, and week-grid selection
    status: completed
isProject: false
---

# Month / Week / Day calendar toggle

The current month-only view is [`MonthCalendarPanel`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\ui\widgets\month_calendar.py) in PODM (not pyPhoTimeline). Events are already time-mapped inside each day cell via `first_timestamp_rel` / `duration_rel` in [`CustomDataDisplayingCalendar.paintCell`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\analysis\UI\CustomCalendarWidget.py). Week/Day will reuse that mapping on a custom hour-scale canvas.

```mermaid
flowchart LR
  header[Nav header toggle]
  stack[QStackedWidget]
  month[StyledMonthCalendar]
  grid[TimedCalendarGrid]
  ds[CalendarDatasource]
  header --> stack
  stack --> month
  stack --> grid
  ds --> month
  ds --> grid
```

## Header

In `MonthCalendarPanel` nav row, insert an exclusive `QButtonGroup` of checkable `QPushButton`s (`Month` / `Week` / `Day`) after the title, reusing `TabFilterButton` QSS from [`design_tokens.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\ui\design_tokens.py) (same pattern as [`DayDetailPanel`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\ui\widgets\day_detail.py)). Default: Month.

Layout: `title  [Month|Week|Day]  stretch  < Prev  Today  Next >`

Title and Prev/Next follow the active mode (times of day stay 12-hour with an a/p suffix):

- **Month:** `%B %Y`; Prev/Next = `showPreviousMonth` / `showNextMonth`
- **Week:** `Dec 14 – 20, 2026` (split-month: `Dec 28 – Jan 3, 2027`); Prev/Next = ±7 days; week starts on `calendar.firstDayOfWeek()` (same as the month grid)
- **Day:** `Wednesday, December 16, 2026`; Prev/Next = ±1 day
- **Today:** select today and jump the visible page to contain it

Switching modes keeps the current primary selected day as the focus (Week shows that day’s week; Day shows that day). Do not auto-select the whole week.

## Shared event paint

Extract the EEG bars / media strip / binge badge from `paintCell` into a helper, e.g. `paint_calendar_day_overlays(painter, content_rect, date, datasource, *, show_video_overlay, binge_font)` in [`CustomCalendarWidget.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\analysis\UI\CustomCalendarWidget.py). Month `paintCell` calls it after the base cell paint. Week/Day call it inside each day column’s timed body (below a small date header). Geometry stays: EEG ~76–90% width, media strip on the right ~16%, Y from `first_timestamp_rel` / `duration_rel`.

On Day (and Week if the column is wide enough), draw a compact 12h start label on EEG bars using `PhoDatetimeHelpers.format_time_of_day_12h` (e.g. `8:55a`).

## Week / Day canvas

New widget [`timed_calendar_grid.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\ui\widgets\timed_calendar_grid.py) (`TimedCalendarGrid(QWidget)`):

- Left gutter with hour ticks (`12a`, `1a`, … `12p`, `11p`)
- Week: 7 day columns; Day: 1 column
- Full 24h fitted to the widget height (same 0–1 mapping as month cells; no scroll for v1)
- Column header: weekday + day number; today highlighted; selected days get the same 2px selection border as `StyledMonthCalendar.paintCell`
- Click a column: same plain / Ctrl / Shift selection as `StyledMonthCalendar.apply_day_click`; emit `daysSelectionChanged` / `daySelectionChanged` so [`main_window._on_days_selected`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\ui\main_window.py) and Day Detail keep working
- `set_datasource` / `set_show_video_overlay` / `set_selected_days` mirror the month calendar

`MonthCalendarPanel` hosts a `QStackedWidget`: page 0 = existing `StyledMonthCalendar`, page 1 = `TimedCalendarGrid`. Legend bar stays above both. `set_datasource`, `set_show_media_overlay`, and `set_selected_days` fan out to the visible widget (and keep the hidden one in sync so toggling is instant).

## Tests

Add [`tests/offline_data_manager/test_calendar_view_modes.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\tests\offline_data_manager\test_calendar_view_modes.py) (offscreen Qt, sample datasource):

- Toggle Month/Week/Day changes stacked page and header text
- Week Prev/Next moves ±7 days and the week range contains the focus date
- Day Prev/Next moves ±1 day
- Selection signals still fire from the week grid
- Existing [`test_calendar_multiselect.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\tests\offline_data_manager\test_calendar_multiselect.py) remains valid

`create_preview_month_calendar()` continues to work for a visual check.

## Out of scope

- pyPhoTimeline `TimelineCalendarWidget`
- Day Detail panel / catalog payload changes
- Persisting view mode (PODM has no QSettings today)
- Scrollable / zoomed 24h viewport
