---
name: Skip cached file probes
overview: Rescans will keep stored creation time and duration for files that have not changed size, and will not run ffprobe or SetFileTime on those files.
todos:
  - id: merge-existing-filelist
    content: Make build_file_list_from_audio_dir keep complete existing rows and only add new paths
    status: completed
  - id: skip-probe-and-settime
    content: Skip ffprobe and SetFileTime in extract_for_csv when creation, duration, and size already match
    status: completed
  - id: report-reused-count
    content: Return and show the reused count from ScanWorker and the CLI unpack sites
    status: completed
  - id: test-cached-skip
    content: Test reuse, new files, missing duration, size changes, and preserved transcript columns
    status: completed
isProject: false
---

# Skip Already-Processed Files on Rescan

A rescan currently rebuilds the filelist from scratch, then runs `ffprobe` and `set_windows_creation_time` on every row. The previous CSV is only used to copy transcript columns back afterward.

Reuse a stored row when it already has both `extracted_creation_time` and `duration (seconds)`, and `size_bytes` still matches `path.stat().st_size`. Those files are not probed and their Windows creation time is not touched. A new file, a missing duration or creation time, or a changed size is still probed.

Directory listing still runs, so new files are added and files that are gone drop out of the CSV.

```mermaid
flowchart TD
    listDir[List media in the directory]
    loadPrev[Load existing filelist if present]
    decide{Stored creation and duration and same size?}
    keep[Keep the stored row]
    probe[ffprobe and SetFileTime]
    write[Recompute duplicates and write CSV]
    listDir --> loadPrev --> decide
    decide -->|yes| keep --> write
    decide -->|no| probe --> write
```

## Changes

- In [`build_file_list_from_audio_dir`](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/scripts/iOSWhisperAppHelpers/extract_m4a_creation_times.py), when the CSV already exists, merge instead of replacing it. Keep prior rows for paths still on disk, including duration, creation time, and transcript columns. Add rows only for newly discovered files. Drop rows whose files are gone. [`ensure_filelist_csv`](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/whisper_timestamped/recording_formats/base.py) stays a fresh write for a new CSV.
- In [`extract_for_csv`](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/scripts/iOSWhisperAppHelpers/extract_m4a_creation_times.py), before `probe_format_metadata` and `set_windows_creation_time`, stat the file and skip both calls when the row is already complete and the size matches. Copy the stored creation time and duration into the output columns. Count these as reused rather than probed.
- Match paths with [`normalize_path_key`](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/whisper_timestamped/path_keys.py) so slash and case differences still hit the cache.
- Update the two unpack sites of the 12-value return, [`ScanWorker.run`](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/scripts/gui/scan_worker.py) and the CLI `main` in the same extract module, to take the extra reused count. The GUI status line should say how many files were reused and how many were probed.
- [`scan_source_to_csv`](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/whisper_timestamped/app_config.py) already calls those two functions, so config scans pick this up without a separate path. `ScanWorker` still calls both, so its cancel and `SystemExit` behavior stays the same. Transcript-column merge after the probe stays in place for rows that were rebuilt.

## Tests

Extend [`tests/test_parallel_scan.py`](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/tests/test_parallel_scan.py) or [`tests/test_recording_formats.py`](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/tests/test_recording_formats.py):

- A second pass over a CSV that already has creation time, duration, and the same `size_bytes` does not call `probe_format_metadata` or `set_windows_creation_time`.
- A new file, a row missing duration, and a file whose size changed are probed.
- Transcript columns on a reused row are still present after the filelist is rebuilt.
