---
name: EyeCam modality pipeline
overview: "Add EyeCam as a first-class PODM modality: find EyeTrackVR and USB EyeCam videos, parse their metadata, and run mEYE ONNX pupillometry plus a classical OpenCV ellipse tracker, following the existing behavior-video catalog/compute/UI/timeline pattern."
todos:
  - id: ingest-recategorize
    content: Add EyeTrackVR/USB EyeCam filename helpers, format hints, sidecar completeness, and recategorize CAM_epocXEyeCamUSB_* as EyeRecordings during media ingest
    status: completed
  - id: eye-package
    content: "Implement eye_video package: recipe, ROI/frame source, mEYE ONNX + classical ellipse extractors, pupil CSV import, blink/pupil postprocess, day store"
    status: completed
  - id: catalog-service-cli
    content: Add eye_results/eye_days tables, OfflineDataService compute methods, pho-eye-video CLI, and run_batch_pipeline --also eye
    status: completed
  - id: podm-timeline-ui
    content: Wire PODM Eye compute/status, pyPhoTimeline PHO_EYE_OUTPUT_ROOT tracks, workspace ActionButton, and AGENTS.md
    status: completed
  - id: deps-tests-verify
    content: uv add onnxruntime, add tests, re-ingest, and smoke-run one EyeTrackVR clip and one USB EyeCam clip
    status: completed
isProject: false
---

# EyeCam (EyeTrackVR / USB EyeCam) modality

## Current state

`EyeRecordings` is already a calendar category, but analysis does not exist.

- EyeTrackVR files live in `H:\ScreenRecordings\EyeTrackerVR_Recordings` (`YYYY-MM-DD HH-MM-SS.mkv`, mostly 176x176 IR crops; some 640x480 Debut close-ups). Catalog: 49 `EyeRecordings` rows. Two clips already have mEYE `*_pupil.csv` sidecars.
- Epoc X USB EyeCam writes `CAM_epocXEyeCamUSB_YYYY-MM-DDTHHMMSS.mkv` (640x480) into `H:\ScreenRecordings\REC_continuous_video_recorder`. Catalog currently tags 39 of these as `WebcamRecordings`.
- Prior pupillometry lives outside this repo: [`EyeTracking/meye`](c:\Users\pho\repos\EyeTracking\meye) with local `meye-2022-01-24.onnx`.
- One 1920x1080 file in the EyeTrackVR folder is a screen capture, not an eye video. Keep it cataloged; analysis should mark low eye probability.

Confirmed scope: both video families; mEYE ONNX plus classical OpenCV ellipse tracking.

## Architecture

Mirror [`behavior_video`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\behavior_video): catalog rows -> per-video cached features -> day stitch -> detectors -> parquet + SQLite status -> PODM / CLI / timeline.

```mermaid
flowchart LR
  Sources["EyeTrackerVR folder + USB EyeCam filenames"] --> Catalog["MediaCatalog EyeRecordings"]
  Catalog --> Frames["FrameSource + square ROI"]
  Frames --> Meye["mEYE ONNX extractor"]
  Frames --> Ellipse["OpenCV ellipse extractor"]
  Csv["Existing *_pupil.csv"] --> Meye
  Meye --> Day["Day stitch + blink/pupil detectors"]
  Ellipse --> Day
  Day --> Store["output/eye_video parquet"]
  Store --> Podm["PODM Eye compute + chips"]
  Store --> Timeline["pyPhoTimeline PHO_EYE_OUTPUT_ROOT"]
```

Keep this in PhoOfflineEEGAnalysis, same as webcam behavior. Do not add a PhoPyBehavioralHelper study folder; this is modality infrastructure, not a one-off analysis.

## 1. Find and recategorize eye videos

In [`video_ingest_helpers.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\video_ingest_helpers.py):

- Add `is_usb_eyecam_filename()` for `CAM_epocXEyeCamUSB_*`.
- Add `is_eyetrackvr_filename()` for `YYYY-MM-DD HH-MM-SS`.
- Extend `format_hint_for_path()` with `epocx_eyecam` and `eyetrackvr`.
- Treat USB EyeCam names as CAM-like for completeness / `.timing.json` sidecar enrichment when a sidecar exists.

In [`media_catalog.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\media_catalog.py) `discover_and_upsert`:

- After parsing a video row, if the filename is USB EyeCam, upsert `category="EyeRecordings"` even when the source spec is `WebcamRecordings`.
- `upsert_video` already overwrites `category` on conflict, so the next media ingest retags the 39 existing USB rows.
- Behavior compute stays `WebcamRecordings`-only, so retagged USB clips leave the webcam pipeline.

Keep [`media_sources.local.yaml`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\config\offline_data_manager\media_sources.local.yaml) roots as they are. USB files remain on disk in the webcam folder; catalog category is what changes. Consolidate will then copy them to `H:\PhoBehaviorProject\RECORDINGS\EyeRecordings`.

Also recognize consolidated copies whose names still match `CAM_epocXEyeCamUSB_*`.

## 2. Parse metadata

Reuse [`VideoMetadataParser`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyLSLhelper\src\phopylslhelper\file_metadata_caching\video_metadata.py) for start datetime, duration, fps, width, height. EyeTrackVR `2024-09-16 18-32-07` and USB `CAM_epocXEyeCamUSB_2026-06-21T163830` already match its datetime regex.

Add eye-specific sidecar helpers in the new package:

- Locate `{stem}_pupil.csv` next to the video.
- Parse mEYE CSV columns `frameN,pupilSize,pupCntr_x,pupCntr_y,eyeProb,blinkProb,processedPupil`, including `tf.Tensor(...)` strings from the old notebook export.
- Record `camera_kind` from resolution/filename: `ir_crop_176`, `visible_closeup_640`, `usb_eyecam`.

Times stay naive local wall-clock at ingest, then convert with existing `localize_naive_filename_datetime` / behavior `to_unix` (`America/Los_Angeles`) for analysis windows.

## 3. New package `src/phoofflineeeganalysis/eye_video/`

Copy the behavior-video split: expensive extractors cache per video; cheap detectors can rerun without re-decoding.

- `recipe.py`: `categories=["EyeRecordings"]`, `sample_fps` default native/30, enabled extractors `meye_onnx` + `classical_ellipse`, detectors `blink`, `eye_open`, `pupil`.
- `frame_source.py`: reuse/adapt behavior `FrameSource`. Default sampling is full frame rate, not 4 fps.
- `roi.py`: 176x176 uses the full frame. 640x480 uses a square crop around the darkest circular iris/pupil region, with center-crop fallback. USB clips often start black; those frames should score as no-eye.
- `meye_backend.py`: load ONNX with `onnxruntime`. Search order: `PHO_EYE_MEYE_MODEL`, `output/eye_video/models/meye-2022-01-24.onnx`, sibling `EyeTracking/meye/models/meye-2022-01-2024.onnx` wait, `meye-2022-01-24.onnx`. Copy into the cache dir on first use. Do not commit the model binary.
- Extractor `meye_onnx`: grayscale resize to model input; emit `pupil_area`, `pupil_x`, `pupil_y`, `eye_prob`, `blink_prob`. If a matching `*_pupil.csv` exists and covers the clip, import it as the mEYE feature table instead of rerunning, unless `--force`.
- Extractor `classical_ellipse`: grayscale, blur, dark-pupil threshold, morph close, largest contour, `cv2.fitEllipse`; emit diameter, center, axis ratio, confidence.
- Postprocess (from the existing notebook): blink frames (`blink_prob > 0.01`) become NaN, linear interpolate, moving median window 7. Store both raw and `processed_pupil`.
- Detectors: `blink` intervals, `eye_open` / closed / missing, `pupil` timeseries (raw + processed diameter/area and center x/y for both algorithms).
- `store.py`: `output/eye_video/videos/<stem>_<key8>/` and `days/<YYYY-MM-DD>/` using the same interval/timeseries schema as behavior.
- `pipeline.py`: catalog `EyeRecordings` canonical videos, extract missing features, stitch local days, write store + catalog status.

Add `onnxruntime` with `uv add onnxruntime` so Windows x64 and macOS arm64 both resolve. OpenCV is already a core dependency. No optional-import guards.

## 4. Catalog, service, CLI, batch, PODM, timeline

- SQLite tables `eye_results` / `eye_days` plus upsert/load helpers, same shape as `behavior_*`.
- [`OfflineDataService`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\service.py): `eye_pipeline`, `compute_eye_videos`, `compute_eye_days`, `eye_status`; attach `eye_status` in `day_records`.
- CLI `pho-eye-video` in [`pyproject.toml`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\pyproject.toml), modeled on [`behavior_video_cli.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\behavior_video_cli.py).
- [`run_batch_pipeline.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\run_batch_pipeline.py): opt-in step `eye` via `--also eye`.
- PODM [`day_detail.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\ui\widgets\day_detail.py) / [`main_window.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\ui\main_window.py): Eye compute button, status chips, Shift+click force recompute. Eye rows are `category=="EyeRecordings"`.
- Timeline: [`timeline_handoff.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\analysis\timeline_handoff.py) sets `PHO_EYE_OUTPUT_ROOT`. In pyPhoTimeline add `rendering/datasources/specific/eye.py` (pupil diameter + blink/eye-open intervals) and wire it in [`timeline_builder.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\timeline_builder.py), copying the behavior datasource.
- Workspace: add an Eye Video ActionButton/task next to Screen Recording in [`PhoOfflineEEGAnalysis_OnlyImportant.code-workspace`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\PhoOfflineEEGAnalysis_OnlyImportant.code-workspace).
- Update [`AGENTS.md`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\AGENTS.md) with the package path, CLI, and timeline env var.

## 5. Tests

Under `tests/eye_video/`:

- Filename recategorization and format hints.
- `*_pupil.csv` parser, including `tf.Tensor` strings.
- Classical ellipse on a synthetic dark circle.
- mEYE ONNX smoke test skipped only if the local model file is absent.
- Pipeline/store roundtrip on a tiny synthetic video.
- Catalog ingest test that a USB EyeCam path becomes `EyeRecordings`.

Do not edit Jupyter notebooks.

## Out of scope

- Changing `continuous_video_recorder` output dirs.
- Live EyeTrackVR OSC / NEXT gaze calibration.
- pho-behavioral-mcp eye provider.
- Pixel-to-millimeter pupil calibration.

## Verification

- `uv sync --all-extras` in PhoOfflineEEGAnalysis.
- Re-ingest media and confirm USB EyeCam rows are `EyeRecordings`.
- Run `pho-eye-video` on one 176x176 EyeTrackVR clip and one USB clip; confirm parquet features, blink intervals, and PODM Eye chips.
- Confirm behavior compute no longer selects `CAM_epocXEyeCamUSB_*`.