---
name: Behavior video analyses
overview: Add a behavior-video analysis package to PhoOfflineEEGAnalysis. It runs pre-trained models (Ultralytics YOLO for detection and pose on the CUDA GPU, MediaPipe for hand and face landmarks) plus heuristic computations over cataloged webcam videos. It produces cached per-video feature tables and an extensible registry of interval/event detectors (presence, movement, hand-to-mouth, drinking, medication candidates). Results are surfaced through a CLI, the service, the Offline Data Manager UI, and a pyPhoTimeline track.
todos:
  - id: deps
    content: Add optional extra behavior-video (ultralytics, mediapipe, CUDA torch index) to pyproject.toml and run uv sync --all-extras; check numpy compatibility
    status: completed
  - id: frame-source
    content: Implement behavior_video/frame_source.py (decimated frames anchored to catalog UTC start) and model_backends.py (lazy YOLO/MediaPipe loaders, CUDA auto)
    status: completed
  - id: extractors
    content: Implement extractor base + registry and the motion_energy, yolo_objects, yolo_pose, mediapipe_hands_face extractors
    status: completed
  - id: detectors
    content: Implement detector base + registry, the standard interval schema, and the presence, movement, hand_to_mouth, drinking, medication_candidate detectors
    status: completed
  - id: pipeline-store
    content: Implement pipeline.py, aggregate.py (day stitching), store.py (Parquet layout + behavior_results SQLite table), recipe.py
    status: completed
  - id: cli-service
    content: Add pho-behavior-video CLI and OfflineDataManagerService compute_behavior_videos / behavior_status / load_behavior_day
    status: completed
  - id: ui
    content: Add Compute behavior actions + status chips in day_detail.py and a _run_job handler in main_window.py
    status: completed
  - id: timeline
    content: Add pyPhoTimeline behavior.py datasources (intervals + movement) and wire into timeline_builder / timeline_handoff
    status: completed
  - id: tests
    content: Add tests with a synthetic video and synthetic feature frames for extractors, detectors, stitching, and registry extensibility
    status: completed
isProject: false
---

# Behavior video analyses for webcam recordings

## Starting point (existing code to reuse)

- Webcam videos are already cataloged: `MediaCatalog` in [media_catalog.py](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/offline_data_manager/media_catalog.py) stores rows with `category == "WebcamRecordings"`, `start_datetime`, `end_datetime`, `fps`, and `duration_sec` (filled by `VideoMetadataParser` plus timing sidecars in `video_ingest_helpers.py`).
- The pattern for versioned, cache-keyed computations comes from `ComputationNode` / `SessionFingerprint` in [protocol.py](PhoPyMNEHelper/src/phopymnehelper/analysis/computations/protocol.py) and the recipe handling in [computation_recipe.py](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/offline_data_manager/computation_recipe.py). The new code copies this style (id + version + params digest feeding the cache key) but keeps its own small registry, so the EEG graph stays untouched.
- The UI job runner is `_run_job` in [main_window.py](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/offline_data_manager/ui/main_window.py). The day view is in [day_detail.py](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/offline_data_manager/ui/widgets/day_detail.py).
- On the timeline side: `IntervalsDatasource` in [interval_datasource.py](pyPhoTimeline/pypho_timeline/rendering/datasources/interval_datasource.py), the video track wiring in [timeline_builder.py](pyPhoTimeline/pypho_timeline/timeline_builder.py), and the line-plot renderers used by `motion.py` and `dose.py`.

## Architecture

```mermaid
flowchart LR
    Catalog["MediaCatalog WebcamRecordings rows"] --> FrameSrc["FrameSource (decimated frames, UTC times)"]
    FrameSrc --> Extractors["Feature extractors (registry)"]
    Extractors --> FeatCache["features.parquet (per video, cached)"]
    FeatCache --> DayAgg["Day stitching across clips"]
    DayAgg --> Detectors["Behavior detectors (registry)"]
    Detectors --> IntervalsOut["intervals.parquet + timeseries.parquet"]
    IntervalsOut --> StatusDB["behavior_results table in SQLite"]
    IntervalsOut --> Timeline["pyPhoTimeline behavior tracks"]
    StatusDB --> UI["Offline Data Manager day view"]
```

The design has two stages, and each stage has its own cache:

- **Extractors** (expensive, run the models) turn frames into a per-video feature table.
- **Detectors** (cheap, pure pandas) turn feature tables into intervals and events.

Changing a detector's parameters, or adding a new detector, never re-runs the models.

## New package: `phoofflineeeganalysis/behavior_video/`

- `frame_source.py`: `FrameSource.iter_frames(video_path, sample_fps=4.0, resize_max=640)`. Uses `cv2` (with `deffcode` as a fallback) and yields `(frame_idx, t_rel_s, t_utc, bgr)`. Times are anchored on the catalog `start_datetime`.
- `model_backends.py`: lazy cached loaders `get_yolo_detector()`, `get_yolo_pose()`, and `get_mediapipe_hands()` / `get_mediapipe_face()`. They auto-select the CUDA device and keep weights under a cache directory from `AppPaths`. Imports are guarded so the base package works without the extra dependencies.
- `extractors/`: a base `FrameFeatureExtractor` (`id`, `version`, `default_params`, `process(frames) -> rows`) and a `register_extractor` decorator. Initial extractors:
  - `motion_energy`: grayscale frame differencing plus Farneback optical-flow magnitude on downscaled frames, giving global and person-bounding-box-masked motion.
  - `yolo_objects`: COCO person, cup, bottle, wine glass, cell phone, and bowl. Records counts, max confidence, and the box nearest each hand.
  - `yolo_pose`: nose, eyes, shoulders, and wrist keypoints with confidences.
  - `mediapipe_hands_face`: hand landmarks and the mouth center from face landmarks.
- `detectors/`: a base `BehaviorDetector` (`id`, `version`, `requires_extractors`, `default_params`, `detect(features_df, params) -> DetectorOutput`) and a `register_detector` decorator. Every detector emits the same interval schema: `start_utc, end_utc, label, detector_id, confidence, video_path, meta_json`, plus optional time series. Initial detectors:
  - `presence`: person confidence plus face/pose visibility, with hysteresis and min-duration merging. Gives `present` and `away` intervals.
  - `movement`: per-bin (default 10 s) motion-energy series plus `still` / `active` / `fidgeting` intervals from quantile thresholds.
  - `hand_to_mouth`: wrist (or hand landmark) to mouth distance, normalized by inter-shoulder width, below a threshold for 0.3 to 8 s.
  - `drinking`: `hand_to_mouth` combined with a cup, bottle, or wine glass box overlapping the active hand, plus a head-tilt cue.
  - `medication_candidate`: a short hand-to-mouth gesture with no container, optionally followed by `drinking` within N seconds. It is labeled as a low-confidence candidate, because COCO has no "pill" class.
  - Adding a new detector means one file with a `@register_detector` class. Optional later hooks (a CLIP verifier, custom-trained YOLO classes) plug in as new extractors.
- `pipeline.py`: `BehaviorVideoPipeline.run_videos(rows, recipe, force=False, progress=None, cancel_event=None)`.
  - Cache key = video path + size + mtime + extractor id, version, and params digest.
  - Detectors run per day after stitching adjacent clips (`aggregate.py`), so intervals that cross file boundaries are merged.
- `store.py`: output layout is `output/behavior_video/<video_stem>_<key8>/{features.parquet, manifest.json}` and `output/behavior_video/days/<YYYY-MM-DD>/{intervals.parquet, timeseries.parquet}`. It also adds a `behavior_results` table to the media catalog SQLite (`video_path, feature_key, status, n_frames, computed_at, error`). The schema is added in `_init_schema`, in the same style as the `media_kind` migration.
- `recipe.py`: a `behavior_recipe` in process defaults/YAML with `sample_fps`, `enabled_extractors`, `enabled_detectors`, and `params_by_detector`. Normalized the same way as `normalize_recipe`.

## Integration

- **Dependencies**: add an optional extra `behavior-video` with `uv add --optional behavior-video ultralytics mediapipe`. Add `torch` and `torchvision` from the PyTorch CUDA index through `[tool.uv.sources]` / `[[tool.uv.index]]` in [pyproject.toml](PhoOfflineEEGAnalysis/pyproject.toml), then run `uv sync --all-extras`.
  - Risk: MediaPipe's numpy pin may conflict with `numpy>=2.0.2`. If it does, I'll stop and ask before falling back to YOLO-pose-only hand-to-mouth.
- **CLI**: a `pho-behavior-video` script (`behavior_video_cli.py`, modeled on `video_catalog_cli.py`) with `--day`, `--since/--until`, `--video`, `--force`, `--detectors-only`, `--list-detectors`.
- **Service**: in [service.py](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/offline_data_manager/service.py), add `compute_behavior_videos(records, progress, cancel_event, **overrides)`, `behavior_status(video_paths)`, and `load_behavior_day(day)`.
- **UI**:
  - In `day_detail.py`: a "Compute behavior" context-menu action and button for webcam rows (and for whole days), and a status chip per webcam row (pending / computed / failed).
  - In `main_window.py`: a `_start_compute_behavior` handler that goes through `_run_job` with cancel support.
- **Timeline (pyPhoTimeline)**: a new `rendering/datasources/specific/behavior.py` with:
  - `BehaviorIntervalsTrackDatasource`, an `IntervalsDatasource` subclass with label-to-color mapping and one row per detector.
  - `BehaviorMovementTrackDatasource`, a line-plot renderer like the motion track.
  - Also adds `build_behavior_tracks(timeline, builder, day_dir_or_dfs)`. It's called from `timeline_builder.py` when webcam videos are added (if results exist), and from the handoff payload in `timeline_handoff.py`.

## Tests

- `tests/behavior_video/`:
  - A synthetic video (moving rectangle) to check that `motion_energy` and the frame timing are correct.
  - Synthetic feature DataFrames for each detector (presence hysteresis, hand-to-mouth plus container leading to `drinking`, merging across clip boundaries).
  - A registry test that a new dummy detector is discovered with no other changes.
  - Tests that need the models are skipped if the models aren't installed.