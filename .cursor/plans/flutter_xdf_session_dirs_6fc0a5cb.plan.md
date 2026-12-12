---
name: Flutter XDF session dirs
overview: Enable Offline Data Manager (and shared HistoricalData discovery) to find nested Flutter exports `session_*/recording.xdf`, and derive recording datetime (and a usable session label) from the parent `session_*` folder name.
todos:
  - id: recursive-get-files
    content: Add recursive=True option to HistoricalData.get_recording_files in PhoPyMNEHelper
    status: completed
  - id: odm-discover-recursive
    content: Pass recursive=True from SessionCatalog.discover_and_upsert
    status: completed
  - id: parent-folder-datetime
    content: Parse recording_datetime from session_* parent when basename has no timestamp
    status: completed
  - id: display-label
    content: Use session_* parent name as UI filename when path is .../recording.xdf
    status: completed
  - id: tests
    content: Add tmp-tree tests for nested Flutter discover + datetime + label
    status: completed
isProject: false
---

# Flutter `session_*/recording.xdf` discovery support

## Problem
Configured Flutter roots already exist in [`paths.local.yaml`](config/offline_data_manager/paths.local.yaml) (`…/FlutterEpocEEG/EmotivSessions`), but discovery uses flat `dir.glob("*.xdf")` and datetime from **basename only**. Nested exports never appear, and `recording.xdf` cannot yield a `recording_datetime`.

Layout to support:

```text
EmotivSessions/
  session_2026-12-08T15-32-15.936809/
    recording.xdf
    session.json
    …
```

## Approach

```mermaid
flowchart TD
  roots["lab_recorder_dirs incl EmotivSessions"] --> discover["discover_and_upsert recursive=True"]
  discover --> getFiles["HistoricalData.get_recording_files recursive"]
  getFiles --> upsert["upsert_session"]
  upsert --> parseDt["_try_parse_recording_datetime"]
  parseDt --> nameFirst["path.name"]
  nameFirst -->|fail / recording.xdf| parent["path.parent.name session_*"]
  upsert --> label["display label: parent session folder when basename is recording.xdf"]
```

Default: enable recursive discovery for ODM catalog upsert (LabRecorder flat trees still work). Parse datetime from parent folder when the basename has none. Do **not** parse `session.json` in this pass (folder name is enough for timestamp / session identity).

## Changes

### 1. Recursive file scan in PhoPyMNEHelper
File: [`../PhoPyMNEHelper/src/phopymnehelper/historical_data.py`](../PhoPyMNEHelper/src/phopymnehelper/historical_data.py)

- Add `recursive: bool = False` to `get_recording_files`.
- When `recursive=True`, collect via `rglob(f"*{ext}")` (dedupe by resolved path; keep existing mtime sort).
- Leave default `False` so FIF/CSV callers stay flat.

### 2. ODM discover uses recursion
File: [`src/phoofflineeeganalysis/offline_data_manager/session_catalog.py`](src/phoofflineeeganalysis/offline_data_manager/session_catalog.py)

- In `discover_and_upsert`, call `HistoricalData.get_recording_files(..., recursive=True)` so `EmotivSessions/session_*/recording.xdf` is found.
- Aligns with existing UI source probes that already estimate counts recursively.

### 3. Datetime from parent `session_*` folder
Same file: `_try_parse_recording_datetime`

- Try `HistoricalData.extract_datetime_from_filename(path.name)` first (LabRecorder-style names unchanged).
- On failure, try `path.parent.name` (e.g. `session_2026-12-08T15-32-15.936809`). Existing regex already matches through seconds; fractional suffix is ignored, which is fine for catalog ordering.
- Optionally share a tiny `extract_datetime_from_path(path)` helper on `HistoricalData` so other callers can reuse basename-then-parent logic.

### 4. Usable display / “source” label for generic basenames
Today `xdf_filename` is always `path.name` (`recording.xdf`), so the day list would show identical names.

- Keep stored `xdf_filename` as the real basename (path reconstruction / sync must not break).
- When building UI records in [`service.py`](src/phoofflineeeganalysis/offline_data_manager/service.py) (~line 515 where `filename` is set), if basename is `recording.xdf` (case-insensitive) and parent name starts with `session_`, set display `filename` to the parent folder name (tooltip already uses full `xdf_path`).
- `source_root` continues to come from `_match_source_root` against configured roots (e.g. `EmotivSessions`).

### 5. Tests
Add cases under [`tests/offline_data_manager/test_session_catalog.py`](tests/offline_data_manager/test_session_catalog.py) (tmp tree):

- Nested `session_2026-12-08T15-32-15.936809/recording.xdf` is discovered with recursion.
- `recording_datetime` parses from the parent folder.
- Flat LabRecorder-style `SomeName_2025-11-04T105347.xdf` still discovers and parses from basename.
- Display filename preference for `recording.xdf` under `session_*` (service or a small pure helper test).

## Out of scope
- Reading Flutter `session.json` device fields
- Lazy `main_analyze_run` import work (separate plan)
- Changing CSV Flutter loaders under `EmotivEEG_FlutterRecordings`
- Making every `get_recording_files` caller recursive by default
