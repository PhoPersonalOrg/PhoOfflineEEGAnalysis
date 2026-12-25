---
name: Async Parallel Scan All
overview: Make Audio Recording Manager's Scan All truly non-blocking by eliminating the watcher feedback storm and main-thread stalls, and run per-directory ScanWorker jobs concurrently up to a bounded limit.
todos:
  - id: extract-csv-hardening
    content: Skip no-op SetFileTime, add CREATE_NO_WINDOW, and support cancel_event in extract_m4a_creation_times.py
    status: completed
  - id: watcher-suppression
    content: Add set_suppressed_roots to FolderWatchWorker and drop events under actively scanned dirs
    status: completed
  - id: scan-worker-updates
    content: Update ScanWorker with non-shadowed signals, cancel_event, off-thread dir check, and SystemExit handling
    status: completed
  - id: main-window-parallel-scan
    content: Implement bounded parallel scan scheduling, duplicate CSV serialization, watcher suppression, batched errors, and async CSV reload in MainWindow
    status: completed
  - id: scan-tests
    content: Add unit tests for ScanWorker, watcher suppression, extract_for_csv cancel/no-op, and parallel scheduling
    status: completed
isProject: false
---

# Async Parallel Scan All

## Why the UI Currently Freezes

`ScanWorker` already runs in a `QThread`, so the freeze shown in the screenshot (`Not Responding`, `Auto-transcribe waiting until idle (289 queued)...`) comes from work happening around and triggered by the scan on the GUI thread:

- **Watcher feedback storm (primary freeze):** In [scripts/iOSWhisperAppHelpers/extract_m4a_creation_times.py](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/scripts/iOSWhisperAppHelpers/extract_m4a_creation_times.py), `extract_for_csv` calls `set_windows_creation_time()` unconditionally on every probed file on Windows, even when its creation time already matches. `FolderWatchWorker` receives `on_modified` events for every touched file and emits `file_ready` in a burst. `MainWindow._on_watch_file_ready` then runs synchronously on the GUI thread for each file, calling `upsert_filelist_csv_row` (full CSV read/rewrite on disk, also racing with `ScanWorker`), `self._model.upsert_row` (triggering `data_changed_signal` -> `_refresh_calendar` and `_update_status_bar`), and `find_matching_transcript` (disk scan).
- **Main-thread blocking around scan lifecycle:**
  - `MainWindow._start_scan_worker` calls `audio_dir.is_dir()` on the GUI thread (can stall on offline/Dropbox/network paths).
  - `MainWindow._reload_merged_data` runs `merge_source_csvs` synchronously on the GUI thread when a batch finishes.
  - `MainWindow._on_scan_error` blocks mid-batch with a modal `QMessageBox.critical` per failed source.
  - `closeEvent` calls `self._scan_worker.quit()`, which is a no-op for a `QThread` without an event loop, then blocks up to 3s per worker.
- **Sequential queue and signal race:**
  - `MainWindow` holds a single `self._scan_worker` and pops one source at a time from `self._scan_queue`.
  - `ScanWorker.finished = pyqtSignal(str, str, object)` shadows `QThread.finished`. When emitted at the end of `run()`, `_on_scan_finished` calls `_drain_scan_queue()`, where `self._scan_worker.isRunning()` can still be `True`, stalling the queue.
  - `ScanWorker.run()` catches `Exception`, missing `SystemExit` raised by `build_file_list_from_audio_dir` on `FileNotFoundError`/`ValueError`.

## Architecture

```mermaid
flowchart TD
    ScanAll["MainWindow._on_scan_all_sources"] --> Suppress["Suppress watched roots & stop discovery"]
    Suppress --> Queue["Populate _scan_queue"]
    Queue --> Drain["_drain_scan_queue (up to max_parallel=4, unique csv_path)"]
    Drain --> W1["ScanWorker 1 (QThread)"]
    Drain --> W2["ScanWorker 2 (QThread)"]
    Drain --> Wk["ScanWorker k (QThread)"]
    W1 --> Done["_on_scan_finished / _on_scan_error"]
    W2 --> Done
    Wk --> Done
    Done -->|"more queued or active"| Drain
    Done -->|"batch complete"| Reload["Background merge_source_csvs -> apply DataFrame on GUI thread"]
    Reload --> Resume["Resume watcher & discovery, show batched errors"]
```

## Planned Changes

### 1. Stop watcher churn and needless timestamp writes
- **[scripts/iOSWhisperAppHelpers/extract_m4a_creation_times.py](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/scripts/iOSWhisperAppHelpers/extract_m4a_creation_times.py):**
  - In `set_windows_creation_time`, read the existing file creation time (via `GetFileTime` on the opened handle) and skip calling `SetFileTime` when it already matches the target (within 1 second / same `FILETIME`).
  - In `probe_format_metadata`, pass `creationflags=subprocess.CREATE_NO_WINDOW` on `win32` (matching [scripts/gui/waveform_cache.py](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/scripts/gui/waveform_cache.py)) so parallel `ffprobe` calls do not spawn console windows in the frozen GUI `.exe`.
  - Add an optional `cancel_event: Optional[threading.Event] = None` parameter to `extract_for_csv` and check it at the top of the `df.iterrows()` loop so scans abort cleanly without writing a partial CSV.
- **[scripts/gui/folder_watch.py](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/scripts/gui/folder_watch.py):**
  - Add `set_suppressed_roots(self, roots: Iterable[Path]) -> None` (protected by `self._lock`) that records resolved directory roots currently being scanned and removes any matching entries already queued in `self._pending`.
  - Ignore events and skip emitting `file_ready` for paths inside a suppressed root (works on both Windows and WSL2 via `Path.resolve().relative_to`).

### 2. Harden `ScanWorker` for parallel, cancellable execution
- **[scripts/gui/scan_worker.py](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/scripts/gui/scan_worker.py):**
  - Define `DEFAULT_MAX_PARALLEL_SCANS = 4`.
  - Rename signals to `progress`, `scan_finished`, `scan_error`, and `scan_cancelled` so `QThread.finished` is not shadowed; include `source_id` in `scan_error` so `MainWindow` knows which concurrent worker failed.
  - Add `request_cancel()` backed by `threading.Event`, passed through to `extract_for_csv(..., cancel_event=...)` and checked before starting `build_file_list_from_audio_dir` and before merging/writing the CSV.
  - Move `audio_dir.is_dir()` check into `run()` (off the GUI thread) and catch `(Exception, SystemExit)` so worker failures always emit `scan_error` instead of silently killing the thread.
  - Emit a `scan_progress` message prefixed with `self.audio_dir.name` so status output stays readable when multiple directories run concurrently.

### 3. Bounded parallel scheduling and non-blocking reload in `MainWindow`
- **[scripts/gui/main_window.py](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/scripts/gui/main_window.py):**
  - Replace single `self._scan_worker` with `self._active_scan_workers: Dict[str, ScanWorker]`, `self._active_scan_csv_keys: Dict[str, str]`, `self._scan_queue: List[str]`, `self._scan_batch_total: int`, `self._scan_batch_done: int`, `self._scan_batch_errors: List[str]`, and `self._scan_batch_active: bool`. Keep references to `self._scan_all_btn`, `self._scan_all_action`, and `self._scan_btn` so they can be disabled while a scan is running.
  - Respect optional `scan_max_workers` pref (clamped to `1..8`, defaulting to `DEFAULT_MAX_PARALLEL_SCANS`).
  - Guard `_on_scan_clicked` and `_on_scan_all_sources` using `bool(self._active_scan_workers or self._scan_queue)` (so a single scan and Scan All do not collide).
  - In `_drain_scan_queue`:
    - While `len(self._active_scan_workers) < max_workers` and `self._scan_queue` has items, pick the next enabled source whose normalized `csv_path` is not currently in `self._active_scan_csv_keys.values()` (deferring colliding paths to avoid concurrent writes to the same CSV).
    - Update suppressed roots on `self._watch_worker` (and keep `_suppressed_scan_roots` on `MainWindow` so `_on_watch_file_ready` also drops any event already queued in Qt's event loop before suppression took effect).
    - Stop any running `DiscoverTranscriptsWorker` when a scan starts so its completion handler cannot overwrite CSVs mid-scan.
    - Connect `worker.finished` (Qt's thread-exit signal) to `worker.deleteLater` and remove the finished worker from `_active_scan_workers` by `source_id` without relying on `isRunning()`.
  - Update `_status_label` with batch progress (`Scanning 2/6 (4 active): <msg>`) and prevent `_on_watch_status` / `_drain_auto_queue` / `_on_discovery_progress` from clobbering it while scanning.
  - Collect errors in `_scan_batch_errors` during a batch instead of showing modal dialogs mid-scan; show one consolidated `QMessageBox.warning` when the batch finishes (keep immediate `QMessageBox.critical` only for single-directory scans).
  - When the batch finishes (`not self._active_scan_workers and not self._scan_queue`):
    - Save prefs once, clear watcher suppression, and kick off a small background `QThread` (with a generation counter) to call `merge_source_csvs(entries)` off the GUI thread, then apply the returned `DataFrame` on the GUI thread via the existing model/sort/filter/column-sizing steps and restart transcript discovery + waveform prefetch.
  - In `closeEvent`, clear `_scan_queue`, call `request_cancel()` on every active `ScanWorker`, wait briefly on each, and stop any in-flight merge worker.

### 4. Tests
- Add unit tests (using `unittest`, matching existing files under [tests/](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/tests)) covering:
  - `ScanWorker` cancellation, missing directory handling (including `SystemExit`), and non-shadowed `QThread.finished`.
  - `FolderWatchWorker.set_suppressed_roots` suppressing events and clearing `_pending` under scanned directories while allowing unrelated directories.
  - `set_windows_creation_time` no-op when creation time already matches (on Windows) and `extract_for_csv` honoring `cancel_event`.
  - Parallel `MainWindow` scan scheduling (bounded concurrency, duplicate `csv_path` serialization, batched error aggregation, and no stall when workers finish quickly).

## Notes
- Follow repo conventions: no single-use top-level helpers, single-line function signatures where concise, two blank lines between class methods, and `## END for ...` comments on `for` loops.
- `scripts/scan_from_config.py` (CLI) is left untouched since the request is specific to GUI Scan All.
