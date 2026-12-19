---
name: IOGraph SQLite load
overview: Add a read-only reader for IOGraph’s `iograph_mouse.sqlite` that produces the same session table as the CSV loader, and use it both when adding an IOGraph timeline track and when classifying binge days.
todos:
  - id: sqlite-reader
    content: Add read-only IOGraphProcessor sqlite master + unix detail helpers and merge them in from_directory
    status: completed
  - id: timeline-folder
    content: Let Add IOGraph Track accept a folder that only contains iograph_mouse.sqlite
    status: completed
  - id: binge-day
    content: Load the local day from the database in the binge pipeline, merge with XDF, and stamp the db mtime
    status: completed
  - id: tests
    content: Cover sqlite master/detail clocks, CSV overlap, and binge day load without XDF
    status: completed
isProject: false
---

# Load IOGraph from its SQLite database

IOGraph already appends mouse samples to `iograph_mouse.sqlite` (`sessions` + `samples`: `t_wall_us`, `t_mono_us`, `x`, `y`). Nothing outside the app reads that file. CSV loading stays as it is. The new reader lives on [`IOGraphProcessor`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\iograph_data.py) so both callers share one implementation and neither imports the IOGraph app package.

```mermaid
flowchart LR
  db["iograph_mouse.sqlite"]
  reader["IOGraphProcessor sqlite reader"]
  csv["CSV folder"]
  timeline["Add IOGraph Track"]
  binge["compute_binge_day"]
  xdf["XDF IOGraph_Mouse"]
  db --> reader
  csv --> timeline
  reader --> timeline
  reader --> binge
  xdf --> binge
```

## Reader in PhoPyMNEHelper

Open the file read-only (`file:...?mode=ro`, `PRAGMA query_only=ON`) so a live WAL writer is not checkpointed or migrated.

- `read_sqlite_master(path, *, t_start_us=None, t_end_us=None, drop_na_coords=True)` returns the existing master columns: `session_index`, `sample_time`, `time`, `x`, `y`, `source_file_name`, `parsed_filename_dt_start`, `parsed_filename_dt_end`.
  - `session_index` is `session_id`.
  - `sample_time` and the parsed start/end are naive local times in `DISPLAY_TIMEZONE` (`America/Detroit`), converted from `t_wall_us`. That matches how absolute CSV filenames are stored, so `master_df_to_detail_df` / `master_df_to_intervals_df` treat SQLite and CSV the same on the timeline.
  - `time` is `t_mono_us // 1000` (session-relative milliseconds, same as the CSV export).
  - `source_file_name` is `iograph_mouse.sqlite#session_<id>`.
  - Null `x`/`y` idle rows are dropped when `drop_na_coords` is set. Optional `t_wall_us` bounds use `idx_samples_wall`.
- `sqlite_detail_df(path, *, t_start_us=None, t_end_us=None)` returns `t,x,y` with **true Unix seconds** `t = t_wall_us / 1e6`, then `ensure_kinematics_on_detail_df`. Binge uses this path. Do not route binge through `master_df_to_detail_df`: that helper timestamps naive datetimes as UTC, which is how CSV tracks already behave and is the wrong clock for sleep windows.
- `from_sqlite(path)` builds a processor from the full master frame.
- `from_directory` keeps scanning `*.csv`. If `<directory>/iograph_mouse.sqlite` exists, append that master frame. Offset SQLite `session_index` above the CSV ids, then drop samples within 1 ms of a SQLite `sample_time` so a CSV export of the same session does not double the trace. SQLite wins.

## Timeline

[`_on_add_iograph_track`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\TimelineWindow\MainTimelineWindow.py) currently returns early when the chosen folder has no `*.csv`. Treat `iograph_mouse.sqlite` as a session source too, then keep calling `IOGraphProcessor.from_directory` so the existing psychomotor + `from_master_df` path is unchanged. `from_iograph_directory` picks the database up through `from_directory`.

## Binge days

In [`iograph_load.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\binge_epochs\iograph_load.py), load the local calendar day with [`local_day_bounds_unix`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\behavior_video\timeutils.py) (`America/Los_Angeles`, same window the rest of the behavior pipeline uses) via `sqlite_detail_df`, and still load XDF `IOGraph_Mouse` streams. Concatenate SQLite first, then append an XDF sample only when no SQLite sample is within 5 ms, so LabRecorder copies do not double speed while XDF-only gaps remain.

[`compute_binge_day`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\binge_epochs\pipeline.py) uses that combined frame when `detail_df` is not injected. Include the database path, mtime, and size in `_source_stamp` so a growing database is not skipped as fresh.

Resolve the database, first hit wins:

- `compute_binge_day(..., sqlite_path=...)`
- `process_defaults["iograph_sqlite_path"]` from [`compute_binge_days`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\service.py)
- `PHO_IOGRAPH_SQLITE`
- `iograph_mouse.sqlite` under `PHO_IOGRAPH_OUTPUT_DIR`, then `E:\Dropbox (Personal)\Databases\UnparsedData\IOGraphOutputs`, then `~/Desktop/IOGraphOutputs`

If none of those files exist, binge stays XDF-only.

## Tests

- PhoPyMNEHelper: write a tiny database with the real schema; `read_sqlite_master` local `sample_time` and `sqlite_detail_df` Unix `t` match `t_wall_us`; `from_directory` prefers the database over an overlapping absolute CSV.
- PhoOfflineEEGAnalysis: a day with an empty XDF list and samples inside the local day still produces binge epochs; a sample also present in an injected XDF frame is not duplicated.
