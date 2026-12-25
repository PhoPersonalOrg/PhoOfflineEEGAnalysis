---
name: Platform-aware path defaults
overview: Replace hardcoded Windows drive-letter defaults in whisper-timestamped with platform-aware POSIX paths so macOS and Linux never create repo folders named `H:` or `F:`.
todos:
  - id: add-default-paths
    content: Add whisper_timestamped/default_paths.py with Windows vs POSIX candidate resolution and env overrides
    status: completed
  - id: wire-format-defaults
    content: Point recording-format, helper, live-transcription, model-root, and Rust discovery defaults at the resolver
    status: completed
  - id: harden-host-path
    content: Share host_path and reject Windows drive-letter paths on native macOS/Linux
    status: completed
  - id: tests-and-docs
    content: Add platform-default tests and update README_RUNNING_CLI.md with POSIX examples
    status: completed
isProject: false
---

# Platform-aware path defaults

## Problem

On macOS, `Path("H:/backups/...")` and `Path(r"F:\AITEMP\...")` are relative. Running format defaults or `process_recordings` from the repo created:

- [`H:/`](H:/) — Just Press Record filelists/transcripts (~112K)
- [`F:/`](F:/) — HuggingFace/Cohere model cache (~4.9G)

[`host_path`](scripts/transcript_outputs.py) only remaps drive letters for WSL (`/mnt/h/...`). Native macOS/Linux leave `H:/...` unchanged, and `.resolve()` then anchors it in the current working directory.

Windows and WSL keep the current `H:/` / `F:/` / `E:/` / `M:/` / `L:/` defaults.

## Chosen POSIX defaults

Shared resolver in a new [`whisper_timestamped/default_paths.py`](whisper_timestamped/default_paths.py). Pick the first existing candidate; otherwise the first POSIX candidate. Never return a drive-letter path on Darwin/Linux.

- Dropbox Databases: `~/Dropbox (Personal)/Databases`, then `~/Dropbox/Databases`
- JPR recordings: `~/Dropbox (Personal)/Databases/Audio Recordings` (dated `YYYY-MM-DD/HH-MM-SS.m4a` files already live here; `nest_one_level=True` already matches)
- JPR transcripts: existing `.../Audio Recordings/TRANSCRIPTIONS` if present, else `.../transcriptions`
- JPR filelists: `.../Audio Recordings` if a `*jpr*file_list*.csv` is already there, else `.../filelists`
- WhisperApp / VoiceMemos: sibling folders under Audio Recordings (`WhisperApp/`, `VoiceMemos/`) — those exports are not on this Mac yet
- PhoLog raw audio / live transcripts: `~/Dropbox (Personal)/Databases/UnparsedData/PhoLogToLabStreamingLayer_logs/...` (already present)
- REC continuous: `~/Movies/REC_continuous_video_recorder` (already present)
- Debut / live EyeTrackerVR: `~/Movies/EyeTrackerVR_Recordings`
- OpenAI Whisper models: `~/.cache/whisper` (already populated; matches the usual Whisper cache). Create the directory if missing so the current `assert model_path_root.exists()` does not fail
- Linux with no Dropbox/Movies: `~/Recordings/...` and `~/Videos/...`

Optional env overrides: `WHISPER_MODEL_PATH_ROOT`, `WHISPER_AUDIO_RECORDINGS_ROOT`, `WHISPER_IPHONE_BACKUP_ROOT`.

```mermaid
flowchart TD
  defaults[Format and model defaults]
  resolver[default_paths resolver]
  win["Windows or WSL: keep H:/ F:/ E:/ M:/ L:/"]
  posix["macOS or Linux: Dropbox home Movies cache"]
  hostPath[host_path]
  defaults --> resolver
  resolver --> win
  resolver --> posix
  posix --> hostPath
  win --> hostPath
```

## Code changes

Wire the resolver into every hardcoded drive-letter default:

- Formats: [`just_press_record.py`](whisper_timestamped/recording_formats/just_press_record.py), [`ios_whisper_app.py`](whisper_timestamped/recording_formats/ios_whisper_app.py), [`voice_memos.py`](whisper_timestamped/recording_formats/voice_memos.py), [`rec_continuous.py`](whisper_timestamped/recording_formats/rec_continuous.py), [`pholog_raw_audio.py`](whisper_timestamped/recording_formats/pholog_raw_audio.py), [`debut.py`](whisper_timestamped/recording_formats/debut.py)
- Model root: [`scripts/process_recordings.py`](scripts/process_recordings.py) (`model_path_root` default `F:\AITEMP\whisper_models`)
- Helpers: [`scripts/iOSWhisperAppHelpers/dedupe_m4a_exports.py`](scripts/iOSWhisperAppHelpers/dedupe_m4a_exports.py)
- Live transcription: [`whisper_timestamped/pho_launch_live_transcription.py`](whisper_timestamped/pho_launch_live_transcription.py), [`whisper_timestamped/mixins/live_whisper_transcription.py`](whisper_timestamped/mixins/live_whisper_transcription.py)
- Rust browser: [`transcript_browser_rs/src/discovery.rs`](transcript_browser_rs/src/discovery.rs) `known_format_default_roots`

Harden path mapping:

- Deduplicate `host_path` so [`scripts/process_recordings.py`](scripts/process_recordings.py) imports the [`scripts/transcript_outputs.py`](scripts/transcript_outputs.py) implementation
- On Darwin/Linux (not WSL), `host_path` raises if given `H:/...` instead of resolving it under cwd
- Keep existing WSL `/mnt/<drive>` conversion

Docs: [`README_RUNNING_CLI.md`](README_RUNNING_CLI.md) currently shows only WSL/`H:/` examples; add macOS Dropbox/Movies examples.

## Tests

Add unit tests that:

- On Darwin/Linux, every format `default_recordings_dir` / `default_output_dir` and the model root are absolute POSIX paths with no `X:` prefix
- Windows/WSL defaults stay `H:/backups/...` and `F:\AITEMP\whisper_models`
- `host_path("H:/backups/x")` still maps to `/mnt/h/backups/x` in WSL, and errors on native macOS

Existing tests that use `H:/...` as synthetic path strings can stay; they do not mkdir those paths.

## Leftover repo folders

Do not delete [`H:/`](H:/) or [`F:/`](F:/) in this change. After defaults are fixed, those untracked folders can be removed separately (`F:/` is a 4.9G misplaced model cache).