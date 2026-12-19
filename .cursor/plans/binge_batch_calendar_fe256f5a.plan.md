---
name: Binge batch calendar
overview: Add a day-scoped binge offline pipeline (IOGraph mouse OR interaction app_focus, classify sleep-window epochs, persist day parquet) wired into the batch pipeline and PODM month calendar as day badges plus day-detail chips.
todos:
  - id: binge-offline-module
    content: Add binge_epochs store + IOGraph and interaction loaders + day pipeline calling classify_binge_epochs(detail_df, interaction_intervals_df) + SQLite day index
    status: completed
  - id: binge-batch-service
    content: Service.compute_binge_days + run_batch_pipeline binge step in default all
    status: completed
  - id: binge-calendar-ui
    content: Month calendar binge badge + legend; Day Detail binge chip; wire into calendar_payload/reload
    status: completed
  - id: binge-offline-tests
    content: Unit tests for store/pipeline round-trip
    status: completed
isProject: false
---

# Binge epochs in offline batch + month calendar

## Why not EEG `extra_goals`

`binge_iograph_sleep` is already registered via `ensure_private_nodes`, but [`process_XDFs_main`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\main_analyze_run.py) does **not** feed IOGraph `detail_df` into graph extras. Putting binge in `computation_recipe.extra_goals` would mostly write empty provenance. Use a **day pipeline** like behavior/interaction instead.

## Architecture

```mermaid
flowchart LR
  Catalog[SessionCatalog XDFs by day] --> Load[Load IOGraph detail from XDF]
  Interact["interaction_events days intervals.parquet"] --> Classify
  Load --> Classify["classify_binge_epochs detail_df + interaction_intervals_df"]
  Classify --> Store["output/binge_epochs/days/YYYY-MM-DD/intervals.parquet"]
  Store --> Index[binge day index]
  Index --> Cal[Month calendar badge]
  Index --> Detail[Day Detail Binge chip]
  Batch[run_batch_pipeline binge step] --> Catalog
```

## 1. Offline binge module (PhoOfflineEEGAnalysis)

Add [`src/phoofflineeeganalysis/binge_epochs/`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\binge_epochs):

- `store.py` — root `output/binge_epochs/`; per day `days/<YYYY-MM-DD>/intervals.parquet` (`start_t`, `stop_t`, `label`, `comment`) + `manifest.json` (`status`, `n_intervals`, `n_minutes`, `xdf_paths`)
- `iograph_load.py` — for a list of XDF paths, extract IOGraph_Mouse Position samples into one `detail_df` (`t`,`x`,`y` + kinematics) using `LabRecorderXDF._is_iograph_stream` / existing XDF load helpers (no Offline→Timeline dep)
- `interaction_load.py` — if `output/interaction_events/days/<YYYY-MM-DD>/intervals.parquet` exists, load it (columns include `start_unix`, `end_unix`, `detector_id`)
- `pipeline.py` — `compute_binge_day(day, xdf_paths, force=...)`: load IOGraph detail and that day's interaction intervals → `classify_binge_epochs(detail_df=..., interaction_intervals_df=...)` → write store; skip when manifest fresh unless `force`. Either input may be missing; binge is the union of mouse bouts and `app_focus` inside sleep.
- `catalog.py` — lightweight SQLite `binge_days(day TEXT PRIMARY KEY, status, n_intervals, n_minutes, day_dir, updated_at)` under the binge root (or next to session catalog); `load_calendar_dataframe()` with `recording_day_date`, `first_timestamp_rel`/`duration_rel` optional for future bars

Classification stays in [`phopybehavioralhelper.routines.binge`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyBehavioralHelper\src\phopybehavioralhelper\routines\binge.py); Offline only orchestrates I/O.

## 2. Service + batch pipeline

- [`OfflineDataManagerService.compute_binge_days`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\service.py) — mirror `compute_interaction_days`: resolve session XDFs per local day from session catalog, call pipeline, refresh binge index
- Call `phopybehavioralhelper.bootstrap.ensure_loaded()` at start of binge compute and at batch `main`
- [`run_batch_pipeline.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\run_batch_pipeline.py):
  - Add step `binge` after `compute`
  - Include `binge` in default `all` (not only `--also`), so normal offline runs populate the calendar
  - Keep `--also binge` valid for running the step alone with other opts

## 3. Month calendar + day detail

- [`calendar_payload`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\service.py) / `CalendarDatasource`: pass binge day index (or merge a boolean / count onto a small DF)
- [`StyledMonthCalendar` / paint path](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\ui\widgets\month_calendar.py) + underlying `CustomDataDisplayingCalendar.paintCell`: corner **Binge** badge when `n_intervals > 0` for that day; add legend entry
- [`day_detail.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\ui\widgets\day_detail.py): day header / chip `Binge: N` (or minutes) when the selected day has binge intervals; pass counts from `records_for_days` / day lookup
- Reload catalogs / binge index on `service.reload()`

## 4. Tests

- Unit: synthetic XDF-like detail → pipeline writes parquet + index row
- Classifier already covered; add Offline store round-trip test

## Non-goals

- No change to public `EEG_COMPUTATION_IDS_ORDERED`
- No time-of-day binge bars on the month cell in v1 (badge + chip only; interval parquet keeps timeline/`BINGE_EPOCHS` track working from disk later if desired)
