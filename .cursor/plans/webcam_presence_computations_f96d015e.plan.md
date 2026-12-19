---
name: Webcam presence computations
overview: Move the offline webcam face-presence analyzer out of continuous_video_recorder into PhoPyBehavioralHelper as two SpecificComputationBase nodes, with per-video sample caching so historical backlogs resume, and emit person-present / no-person-present epochs plus person-entered / person-left events with confidences.
todos:
  - id: deps-layout
    content: Add opencv-python/numpy and create webcam_presence package with face detector (confidence, DNN/Haar) plus model fetch script
    status: completed
  - id: samples-node
    content: "Implement webcam_face_samples: 1 Hz sampling, per-video DiskComputationCache, small manifest return"
    status: completed
  - id: epochs-node
    content: "Implement webcam_person_presence: coverage-aware epochs and enter/leave events with scores, plus registry runner"
    status: completed
  - id: cli
    content: Add pho-webcam-presence CLI for folder/file backlogs, cache dir, and optional long-absence report
    status: completed
  - id: tests
    content: Port synthetic timeline/cache tests into PhoPyBehavioralHelper
    status: completed
  - id: recorder-cleanup
    content: Remove offline analyzer from continuous_video_recorder and point README at the new CLI
    status: completed
isProject: false
---

# Webcam person-presence computations

Move the offline analyzer in [continuous_video_recorder/src/presence_gap_analysis.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\continuous_video_recorder\src\presence_gap_analysis.py) and [face_presence.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\continuous_video_recorder\src\face_presence.py) into private [PhoPyBehavioralHelper](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyBehavioralHelper). Live `detector.py` (MOG2 + face for capture) stays in the recorder.

This follows the screen-recording computation pattern ([ScreenRecordingComputationBase](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\analysis\computations\specific\screen_recording\base.py) + `GraphExecutor` + `DiskComputationCache`), which is efficient for an unchanged video set. It is not efficient alone for a growing backlog: the session fingerprint covers every file, so one new video misses the whole-set pickle and would re-decode everything. The sampling node therefore also writes a **per-video** pickle in the same cache (path + size + mtime + sample params). A later batch only decodes new or changed files, then re-stitches epochs (cheap).

The existing YOLO `PresenceDetector` in PhoOfflineEEGAnalysis `behavior_video` stays as the heavier desk-behavior pipeline. This computation is the lightweight OpenCV face-in-frame pass and does not import Offline.

```mermaid
flowchart LR
  videos[Folder or videos_df] --> samplesNode[webcam_face_samples]
  samplesNode --> perVideo[Per-video pickle cache]
  samplesNode --> manifest[Small manifest]
  manifest --> epochsNode[webcam_person_presence]
  perVideo --> epochsNode
  epochsNode --> result[epochs_df and events_df]
  result --> diskCache[DiskComputationCache whole-set pickle]
```

## Nodes

New package `phopybehavioralhelper/analysis/computations/specific/webcam_presence/`, registered by the existing `ensure_private_nodes` walk (same as [binge_iograph.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyBehavioralHelper\src\phopybehavioralhelper\analysis\computations\specific\binge_iograph.py)). EEG default goal lists stay unchanged, so PODM will not run this unless asked.

Input is a videos frame on `ctx.extras["webcam_videos_df"]` with `video_file_path` and optional `video_start_datetime` / `start_datetime`. Missing starts come from `CAM_` / `Debut_` filenames (naive local wall clock, then UTC unix), else file mtime. A `WebcamPresenceRegistryHelper` normalizes that frame, fingerprints path+size+mtime, and runs the graph the way `ScreenRecordingRegistryHelper` does.

**`webcam_face_samples` (version `1`)** — expensive decode.

- OpenCV DNN ResNet-10 SSD when `deploy.prototxt` + caffemodel exist; Haar cascade otherwise. Same models as the recorder; `--models-dir` or `PHO_FACE_MODELS_DIR`. A small fetch script lives in the helper.
- Sample about once per second (`sample_interval_seconds`, default `1.0`). Each sample stores `t` (unix), `confidence` (max DNN score, or `1.0`/`0.0` for Haar), `present` (`confidence >= face_confidence`, default `0.5`), `offset_seconds`, `video_file_path`, `detector_backend`.
- Per-video `DiskComputationCache` blob keyed by that file’s fingerprint and sample params. `compute` returns only a manifest (cache keys + paths), not the full sample table, so the whole-set pickle stays small.

**`webcam_person_presence` (version `1`)** — depends on the samples node.

- Loads cached samples, sorts by `t`, and breaks coverage where the gap between samples exceeds `max_gap_s` (default `2 * sample_interval`). Unrecorded time is unlabeled, including holes between hourly files.
- Epochs use the screen interval columns: `t_start`, `t_end`, `t_duration`, `start_t_rel`, `end_t_rel`, `label`, `score`, `video_file_path`. Labels are `person_present` and `no_person_present`. `score` is mean sample confidence for present epochs, and mean `1 - confidence` for absent epochs (higher means more confident in that label). Epochs may span files; `video_file_path` is the file at `t_start`.
- Events use the screen event columns: `t`, `t_rel`, `label`, `score`, `video_file_path`. `person_entered` / `person_left` fire only when the label flips inside continuous coverage. A clip that opens already present is a present epoch and does not invent an enter at t0. `score` is the confidence of the first sample of the new state.
- Short flicker is dropped with `min_present_s` (default `1`) and `min_absent_s` (default `2`) before events are emitted. Those params are on this node only, so changing them does not re-decode video.

`run_webcam_presence(videos_df, cache_dir, ...)` returns `{epochs_df, events_df}`.

## Batch CLI

Console script `pho-webcam-presence` in the helper (uv):

```powershell
uv run --project C:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyBehavioralHelper pho-webcam-presence "H:\PhoBehaviorProject\RECORDINGS\WebcamRecordings" --recursive --cache-dir F:\FastSwap\Databases\AnalysisData\webcam_presence_cache --report presence.parquet
```

Also accepts explicit files. `--min-absence-minutes` only filters the console / optional JSON report (the old 90-minute gap listing); the cached result is still every epoch and event. `--refresh-samples` ignores per-video hits. Default cache dir is `<first input>/.webcam_presence_cache`.

Add `opencv-python` and `numpy` as real dependencies of PhoPyBehavioralHelper (`uv add`), so discovery does not silently skip the nodes. No optional-import guard.

## Recorder cleanup

Delete the offline modules, their tests, `examples/analyze_presence_gaps.py`, and the `analyze-presence-gaps` script entry. Update the recorder README to point at `pho-webcam-presence`. Leave live `src/detector.py`, `models/`, and `scripts/fetch_face_models.py` in place for capture.

## Tests

Port the synthetic timeline tests into PhoPyBehavioralHelper (filename parse, coverage-gap split, present/absent epochs, enter/left only on flips, per-video cache hit). Epoch tests stay free of video files; detector confidence is injected as a sample table.
