---
name: Multi-day calendar select
overview: Add Ctrl+LMB toggle and Shift+LMB range multi-day selection on the Offline Data Manager month calendar, and drive the right Day Detail list/header/actions from the full selected-day set.
todos:
  - id: cal-multi-state
    content: "StyledMonthCalendar: Ctrl toggle / Shift range / paint all selected days"
    status: completed
  - id: panel-api
    content: "MonthCalendarPanel: daysSelected signal + selected_days_utc / set_selected_days"
    status: completed
  - id: service-days
    content: service.records_for_days + day_records wrapper
    status: completed
  - id: wire-detail
    content: main_window + DayDetailPanel multi-day header/labels/Open Days
    status: completed
  - id: tests
    content: Calendar selection, records_for_days, Day Detail header/actions tests
    status: completed
isProject: false
---

# Multi-day calendar selection

## Current state
- [`month_calendar.py`](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/offline_data_manager/ui/widgets/month_calendar.py): `StyledMonthCalendar` paints a border only for `selectedDate()`; `MonthCalendarPanel.daySelected` emits one UTC day from `CustomDataDisplayingCalendar.daySelectionChanged`.
- [`CustomCalendarWidget.py`](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/analysis/UI/CustomCalendarWidget.py): `QCalendarWidget` is single-select; `selectionChanged` → one day.
- [`main_window.py`](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/offline_data_manager/ui/main_window.py): `_on_day_selected` / `_refresh_calendar_and_day` call `service.day_records(one_day)` then `day_detail_panel.set_day_records(day, records)`.
- [`day_detail.py`](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/offline_data_manager/ui/widgets/day_detail.py): header and **Open Day** assume one day; Compute / Timeline / Batch Lab already operate on *all loaded EEG records* when nothing in the list is selected, so they work for a multi-day union once the list is filled.

`QCalendarWidget` cannot natively multi-select; selection must be tracked separately and painted manually.

## Interaction model (fixed)
- **Plain LMB**: select only that day; set range-anchor to it.
- **Ctrl+LMB**: toggle that day in/out of the selection set; keep/update anchor to the clicked day.
- **Shift+LMB**: replace selection with the inclusive contiguous span from anchor → clicked day (standard explorer behavior).
- Empty selection is not allowed: if Ctrl toggles out the last day, keep that day selected.
- Cross-month spans are allowed (`QDate.addDays`).

## Implementation

### 1. Calendar multi-select state + painting
In [`StyledMonthCalendar`](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/offline_data_manager/ui/widgets/month_calendar.py) (keep legacy single-select calendar unchanged):
- Track `_selected_days: Set[QDate]` and `_range_anchor: QDate`.
- Override `mousePressEvent`: call `super()` so `selectedDate()` becomes the clicked day, then apply plain/Ctrl/Shift rules; `updateCells()`; emit multi-select change.
- Sync `_selected_days` when `setSelectedDate` / Today / programmatic `set_selected_day` runs (single-day replace).
- Extend `paintCell` so the focus border is drawn for **every** day in `_selected_days`, not only `selectedDate()`.

### 2. Panel API / signals
In `MonthCalendarPanel`:
- Add `daysSelected = pyqtSignal(list)` (sorted list of UTC-midnight `datetime`).
- Keep emitting `daySelected` with the primary/clicked day for backward compatibility.
- Add `selected_days_utc() -> List[datetime]` and `set_selected_days(days)` (normalize, set primary `selectedDate` to last/first, refresh paint).
- `selected_day_utc()` remains the primary/clicked day.

### 3. Service: multi-day records
In [`service.py`](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/offline_data_manager/service.py):
- Add `records_for_days(days: Sequence[datetime], ...)` that loads `calendar_payload` once and keeps sessions/media whose `recording_day_date` is in the UTC-day set (same record shape as `day_records`), sorted chronologically.
- Keep existing `day_records(day)` as a thin wrapper calling `records_for_days([day])`.

### 4. Wire main window
In [`main_window.py`](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/offline_data_manager/ui/main_window.py):
- Connect `calendar_panel.daysSelected` → `_on_days_selected(days)`.
- `_refresh_calendar_and_day` / selection handlers load via `records_for_days(selected_days)` and pass the day list into Day Detail.
- Initial jump still picks one latest day, then sets a single-day selection.

### 5. Day Detail titles + buttons
In [`day_detail.py`](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/offline_data_manager/ui/widgets/day_detail.py):
- Store `_current_days: List[datetime]`; change `set_day_records` to accept `day` **or** `days` (normalize to a sorted list).
- Header examples:
  - 1 day: `2026-11-18 — N session(s), M media` (unchanged)
  - Contiguous multi: `2026-11-12 → 2026-11-18 (7 days) — N session(s), M media`
  - Sparse Ctrl multi: `3 days selected — N session(s), M media`
- Rename **Open Day (k)** → **Open Days (k)** when `len(days) > 1`; tooltips say “selected day(s)”.
- Whole-scope fallbacks (`compute_target_eeg_records`, Timeline, Batch Lab) already use `day_eeg_records()` (= all loaded EEG); only labels/tooltips need “day(s)” / “selected days” wording. Context-menu “Open All Day …” becomes “Open All Sessions in Selection (…)”.

```mermaid
flowchart LR
  click[Calendar_LMB_Ctrl_Shift] --> multiState[StyledMonthCalendar_selected_days]
  multiState --> daysSelected[daysSelected_signal]
  daysSelected --> mainWin[main_window_on_days_selected]
  mainWin --> svc[service_records_for_days]
  svc --> detail[DayDetailPanel_set_day_records]
  detail --> actions[Compute_Timeline_BatchLab_OpenDays]
```

### 6. Tests
- Unit: Ctrl toggle / Shift range / plain replace on `StyledMonthCalendar` (or panel helpers) with offscreen Qt.
- Service: `records_for_days` unions two sample days and preserves sort.
- UI smoke: after setting two selected days, Day Detail header mentions range/count and Compute/Timeline whole-scope targets all EEG in the union.

## Out of scope
- Changing the older standalone Session Calendar UI in `CustomCalendarWidget` beyond what ODM already uses.
- Drag-select across cells (only Ctrl toggle + Shift range as requested).
