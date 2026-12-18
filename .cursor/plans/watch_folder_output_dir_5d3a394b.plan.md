---
name: Watch Folder Output Dir
overview: Add per-watch-folder `default_output_dir` support (relative to each watch folder or absolute) to `SettingsDialog`, persist it through `normalize_watch_folders`, sync it with `SourceSpec`, and fix auto-transcribe skip-if-exists and fallback output resolution.
todos:
  - id: completeness
    content: Preserve and default default_output_dir in default_watch_folders, normalize_watch_folders, and fix output_dir_for_format fallback in completeness.py
    status: completed
  - id: settings-dialog
    content: Add Output dir column, Set output... picker, default inference on Add folder, and hint text in settings_dialog.py
    status: completed
  - id: main-window
    content: Wire watch_folder default_output_dir into _output_dir_for_row, _enqueue_auto_transcribe, _upsert_watched_recording, and bidirectional SourceSpec sync in _on_settings_clicked in main_window.py
    status: completed
  - id: tests
    content: Update/add tests in test_settings_dialog.py and test_recording_completeness.py and run pytest
    status: completed
isProject: false
---

# Per-Watch-Folder Transcript Output Directory

## Goal

Give each entry in **Settings -> Watch folders** its own `default_output_dir` (defaulting to relative `transcriptions`), matching the existing `SourceSpec.default_output_dir` convention in `*.arm.config` and **File -> Edit Sources...**, so prefs round-trip cleanly and auto-transcribe checks and writes to the same per-folder output path.

## Resolution Flow

```mermaid
flowchart TD
    Row[Recording row / watched file] --> Src{Matching SourceSpec has default_output_dir?}
    Src -->|Yes| ResolveSrc[resolve_source_output_dir relative to audio_dir]
    Src -->|No| Watch{Matching watch_folder has default_output_dir?}
    Watch -->|Yes| ResolveWatch[Resolve relative to watch folder path]
    Watch -->|No| Prefs{Settings Default output dir set?}
    Prefs -->|Yes| UsePrefs[Use transcribe_output_dir]
    Prefs -->|No| Fmt[output_dir_for_format fallback]
```

## Changes

- **Persist and default `default_output_dir` in [whisper_timestamped/recording_formats/completeness.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\whisper-timestamped\whisper_timestamped\recording_formats\completeness.py):**
  - In `default_watch_folders()`, include `"default_output_dir"` for each entry: relative path from `root` to `fmt.default_output_dir` when it is under `root` (yielding `"transcriptions"` for standard formats), else `str(fmt.default_output_dir)` or `"transcriptions"` when `None`.
  - In `normalize_watch_folders()`, preserve `"default_output_dir": str(item.get("default_output_dir") or item.get("output_dir") or "").strip()`. This also automatically fixes `scripts/reprocess_non_cohere.py` when running from `watch_folders` without `sources`.
  - In `output_dir_for_format()`, when `recordings_dir` is provided and differs from `fmt.default_recordings_dir`, return `Path(recordings_dir) / "transcriptions"` instead of the format's hardcoded `fmt.default_output_dir`.

- **Add `Output dir` column and picker in [scripts/gui/settings_dialog.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\whisper-timestamped\scripts\gui\settings_dialog.py):**
  - Expand the Watch folders table from 4 to 5 columns: `["On", "Format", "Folder", "Output dir", "Recursive"]` (slightly widen default dialog width from `920` to `1040` / minimum `860` so both path columns breathe).
  - Make `Output dir` an editable `QTableWidgetItem` populated from `spec.get("default_output_dir") or ""`, with tooltip showing the resolved path (reusing `resolve_source_output_dir` or `Path(folder) / rel`) and a short hint note explaining that relative paths resolve inside each watch folder and blank falls back to **Settings -> Transcription -> Default output dir**.
  - Update `_fit_watch_table_columns()` to keep `On` and `Recursive` fixed, `Format` interactive (min 200), `Output dir` interactive (min 180, or stretched alongside `Folder`), and `Folder` stretched.
  - Add a **Set output...** button next to **Add folder...** / **Remove** that opens `QFileDialog.getExistingDirectory` starting at the current resolved output dir (or `<folder>/transcriptions`) and stores a relative POSIX/string path when the chosen directory is inside the watch folder, or an absolute path otherwise.
  - In `_add_folder()`, populate `"default_output_dir"` via `infer_default_output_dir(...)` from `whisper_timestamped.app_config`, falling back to `"transcriptions"`.
  - In `folders()`, emit `"default_output_dir"` from the new column.

- **Use and sync `default_output_dir` in [scripts/gui/main_window.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\whisper-timestamped\scripts\gui\main_window.py):**
  - Add `_watch_spec_for(self, format_id: str, path: Path) -> Optional[Dict[str, Any]]` (reused by `_watch_root_for`).
  - In `_output_dir_for_row()`, check matching `watch_folder` `default_output_dir` (via `resolve_source_output_dir` on a temporary `SourceSpec`) right after `SourceSpec` and before `_prefs_output_dir()` / `output_dir_for_format()`.
  - In `_enqueue_auto_transcribe()`, replace `output_dir_for_format(fmt, self._watch_root_for(format_id, full_path))` with `self._output_dir_for_row(row)` so skip-if-exists checks the same folder `_drain_auto_queue()` writes to.
  - In `_upsert_watched_recording()`, pass `default_output_dir` from the matching watch spec into `upsert_source(...)` when creating a new `SourceSpec`.
  - In `_on_settings_clicked()`:
    - Before opening `SettingsDialog`, enrich a copy of `watch_folders` so any entry with an empty `default_output_dir` inherits the matching `SourceSpec.default_output_dir` (if present).
    - On Save, sync each saved watch folder's `default_output_dir` back to any matching `SourceSpec` (found via `find_source_id_by_audio_dir`) when changed, calling `self._mark_config_dirty()` if any source changed.

- **Update and add unit tests:**
  - [tests/test_settings_dialog.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\whisper-timestamped\tests\test_settings_dialog.py): update `test_round_trip_accessors` for `"default_output_dir"` (relative and absolute).
  - [tests/test_recording_completeness.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\whisper-timestamped\tests\test_recording_completeness.py): verify `default_watch_folders()` emits `"transcriptions"`, `normalize_watch_folders()` preserves `"default_output_dir"` (and accepts `"output_dir"` alias), and `output_dir_for_format()` uses `<recordings_dir>/transcriptions` when `recordings_dir` differs from `fmt.default_recordings_dir`.

## Verification

- Run `uv run pytest tests/test_settings_dialog.py tests/test_recording_completeness.py tests/test_app_config.py` in `whisper-timestamped`.
