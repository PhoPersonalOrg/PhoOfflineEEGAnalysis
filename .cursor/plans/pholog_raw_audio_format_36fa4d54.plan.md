---
name: PhoLog raw audio format
overview: "Add a dedicated `pholog_raw_audio` RecordingsFormat in whisper-timestamped that discovers PhoLogToLabStreamingLayer `raw_audio/*.wav` files, reads their `.json` sidecars for wall/LSL timing, and gates folder-watch completeness on `complete: true`."
todos:
  - id: format-module
    content: Add pholog_raw_audio.py with parse/sidecar helpers and PhoLogRawAudioFormat
    status: completed
  - id: registry-exports
    content: Register format in registry.py and export from __init__.py
    status: completed
  - id: completeness-watch
    content: Wire *_audio.json sidecar mapping and complete-flag gate in completeness.py
    status: completed
  - id: tests-docs
    content: Update recording_formats/completeness/app_config tests and README example format_id
    status: completed
isProject: false
---

# PhoLog raw_audio recording format

## Context

PhoLog writes crash-recoverable WAVs under `{xdf_folder}/raw_audio/` ([`raw_audio.py`](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/PhoLogToLabStreamingLayer/src/phologtolabstreaminglayer/features/raw_audio.py)):

- Media: `{YYYYMMDD_HHMMSS}_audio.wav` (16 kHz mono PCM_16)
- Sidecar: `{YYYYMMDD_HHMMSS}_audio.json` via `path.with_suffix(".json")`
- Sidecar fields used for ingest: `start_datetime`, `start_lsl_clock`, `stop_lsl_clock`, `frames_written`, `sample_rate`, `channels`, `fmt`, `complete`

whisper-timestamped already has a format plugin system ([`recording_formats/`](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/whisper_timestamped/recording_formats/)). Config examples currently point `pholog_raw` at `format_id: "ios_whisper_app"` as a stopgap ([`json_source_configs` plan out-of-scope note](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/.cursor/plans/json_source_configs_dece2b39.plan.md)).

Implement by mirroring the sidecar-aware CAM format in [`rec_continuous.py`](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/whisper_timestamped/recording_formats/rec_continuous.py).

## Locked decisions

- **format_id:** `pholog_raw_audio` (label: `PhoLog raw_audio`)
- **input_mode:** `directory` (same as CAM)
- **Default root:** `E:/Dropbox (Personal)/Databases/UnparsedData/PhoLogToLabStreamingLayer_logs/raw_audio` with `transcriptions/` and `filelists/` under that folder
- **Match rule:** stem `^\d{8}_\d{6}_audio$` + extension `.wav`
- **Creation time:** prefer sidecar `start_datetime` (ISO → local `YYYY-MM-DD HH:MM:SS`); else parse filename `YYYYMMDD_HHMMSS` as naive local wall clock
- **Extra filelist columns:** `audio_sidecar`, `start_lsl_clock`, `stop_lsl_clock`, `frames_written`, `sample_rate`, `complete`
- **Watch completeness:** when sidecar exists, require `complete is true` (parallel to CAM requiring `wall_clock_stop_unix`); map `*_audio.json` watch events → `*_audio.wav`

```mermaid
flowchart LR
  rawDir["raw_audio/*.wav"] --> fmt[PhoLogRawAudioFormat]
  sidecar["*_audio.json"] --> fmt
  fmt --> filelist[filelist CSV]
  filelist --> table[GUI / process_recordings]
  watch[folder_watch] --> completeCheck["complete == true"]
  completeCheck --> table
```

## Implementation

### 1. New format module

Add [`whisper_timestamped/recording_formats/pholog_raw_audio.py`](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/whisper_timestamped/recording_formats/pholog_raw_audio.py):

- Helpers: `parse_pholog_audio_filename`, `sidecar_path_for` (`path.with_suffix(".json")`), `read_audio_sidecar`
- Class `PhoLogRawAudioFormat(RecordingsFormat)` with the locked defaults above
- `matches_file` / `extract_creation_time` / `extra_row_fields` as described

### 2. Registry + package exports

- Register in [`registry.py`](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/whisper_timestamped/recording_formats/registry.py) `_DETECT_ORDER` (before catch-all formats; `.wav` does not collide with iOS `.m4a`/`.caf`)
- Export from [`__init__.py`](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/whisper_timestamped/recording_formats/__init__.py)

### 3. Completeness / watch wiring

Update [`completeness.py`](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/whisper_timestamped/recording_formats/completeness.py):

- Recognize PhoLog sidecars: path matches `*_audio.json` (not CAM `*.timing.json`)
- `recording_path_for_event` / `skip_watch_reason`: map/skip those JSON files to/from the `.wav`
- `is_recording_complete`: for `fmt.id == "pholog_raw_audio"`, if sidecar present return whether `complete` is true; if missing, fall back to exclusive-open like CAM

### 4. Docs + example config

- Update [README_RUNNING_CLI.md](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/README_RUNNING_CLI.md) example: `pholog_raw` → `format_id: "pholog_raw_audio"`
- Mention the format in any CLI format-id list if one exists nearby

### 5. Tests

Extend [`tests/test_recording_formats.py`](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/tests/test_recording_formats.py):

- Registry includes `pholog_raw_audio`
- Filename parse / match / reject
- Sidecar preferred creation time + filename fallback
- `extra_row_fields` from sidecar
- `detect_format` on a folder of `*_audio.wav`

Extend [`tests/test_recording_completeness.py`](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/tests/test_recording_completeness.py):

- Sidecar `complete: false` → incomplete; `complete: true` + stable size → complete
- JSON watch path maps to WAV

Optionally adjust [`tests/test_app_config.py`](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/tests/test_app_config.py) example source to use `pholog_raw_audio` (keeps docs/tests aligned).

## Out of scope

- Changes inside PhoLogToLabStreamingLayer (writer already correct)
- Aligning transcripts to XDF/EEG via LSL clocks beyond storing sidecar fields in the filelist
- Migrating existing on-disk `.arm.config` files automatically