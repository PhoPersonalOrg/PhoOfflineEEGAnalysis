---
name: Interaction events pipeline
overview: "Add end-to-end ingest and analysis for continuous_video_recorder's InteractionEvents modality: catalog `.jsonl` logs in PODM, run day-level detectors into parquet/timeline tracks, and wire the live LSL `InteractionEvents` stream (plus XDF replay) into pyPhoTimeline."
todos:
  - id: catalog-modality
    content: Add InteractionEvents media category, media_sources.yaml root, and events-kind discover_and_upsert for .jsonl
    status: completed
  - id: offline-package
    content: "Implement interaction_events package: parse, detectors (app_focus, window_lifecycle, ui_actions, switch_rate), pipeline, store, recipe"
    status: completed
  - id: podm-cli-ui
    content: Wire pho-interaction-events CLI, service methods, day_detail Interaction button/status, optional batch step
    status: completed
  - id: live-xdf-timeline
    content: Add _is_interaction_stream; LiveInteractionEventsTrackDatasource; XDF stream_to_datasources branch; day parquet timeline tracks + handoff
    status: completed
  - id: tests
    content: Synthetic JSONL detector/catalog tests + live discovery unit test for InteractionEvents
    status: completed
isProject: false
---

# Interaction-events live + offline pipeline

## Context

`interaction-events` (`continuous_video_recorder`) already records UI state changes (focus, window lifecycle, control invoke, menus, file paths) to:

- Live LSL stream `InteractionEvents` / type `Events` (2× `cf_string`: summary + JSON metadata) — see [`continuous_video_recorder\config_interaction.yaml`](continuous_video_recorder/config_interaction.yaml)
- Offline `interaction_*.jsonl` (+ `.txt`) under `./interaction_logs`

PhoOffline has **no** wiring yet. pyPhoTimeline live discovery only treats a hard-coded Markers allowlist as logs (`LabRecorderXDF._is_log_stream` in [`PhoPyMNEHelper\src\phopymnehelper\xdf_files.py`](PhoPyMNEHelper/src/phopymnehelper/xdf_files.py) ~389–390), so `InteractionEvents` currently logs as unsupported.

Template to copy: **behavior_video** (catalog → detectors → day parquet → PODM button → timeline tracks), not the screen-recording SpecificComputation graph.

**Out of scope:** pho-behavioral-mcp provider (can follow later).

```mermaid
flowchart TB
  subgraph live [Live]
    Rec["interaction-events recorder"] --> LSL["LSL InteractionEvents"]
    LSL --> LiveTL["pyPhoTimeline LiveInteraction track"]
    LSL --> LR["LabRecorder XDF"]
  end
  subgraph offline [Offline]
    JSONL["interaction_logs/*.jsonl"] --> Catalog["MediaCatalog InteractionEvents"]
    Catalog --> Pipe["interaction_events pipeline"]
    Pipe --> DayPQ["days/YYYY-MM-DD intervals+timeseries"]
    DayPQ --> PODM["PODM day UI + CLI"]
    DayPQ --> TL["pyPhoTimeline interaction tracks"]
    LR --> XDFTrack["XDF InteractionEvents track"]
  end
```

## 1. Catalog: new media modality for JSONL

In PhoOfflineEEGAnalysis:

- Extend [`media_modalities.py`](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/offline_data_manager/media_modalities.py):
  - Category `InteractionEvents`
  - `media_kind: "events"`, extensions `[".jsonl"]`
  - Display label / palette hex; filter token `interaction`
  - Prefer a dedicated session chip `Interaction` when stream name is `InteractionEvents` (today `"event"` collapses into Markers)
- Add source root in [`media_sources.yaml`](PhoOfflineEEGAnalysis/config/offline_data_manager/media_sources.yaml) (mirror desktop_recordings):

```yaml
InteractionEvents:
  - path: C:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/continuous_video_recorder/interaction_logs
    recursive: false
```

- Extend [`media_catalog.py`](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/offline_data_manager/media_catalog.py) `discover_and_upsert` with an `events` branch:
  - Scan `.jsonl` (skip `.txt` / `logs/`)
  - Parse start from filename `interaction_%Y-%m-%d_%H-%M-%S` (+ optional `_segNNN`) as **local wall-clock** (same convention as recorder filenames)
  - Duration / end from first–last `wall_clock_unix` (or `session_start`/`session_stop`) via a small JSONL peek helper
  - Upsert via existing `upsert_video` with `media_kind="events"`
- Calendar / day-detail: show InteractionEvents rows like other media; skip video-only actions (Behavior, screen) for this kind

## 2. Offline analysis package `phoofflineeeganalysis/interaction_events/`

Lighter than behavior_video (no frame extractors). Structure:

| Module | Role |
|--------|------|
| `parse.py` | Load JSONL → canonical events DataFrame (`event_type`, `summary`, `wall_clock_unix`, `lsl_local_clock`, window/process/control/path, `meta_json`) |
| `recipe.py` | `enabled_detectors`, params, `output_root` |
| `detectors/` | `@register_detector` registry (behavior-style) |
| `intervals.py` | Reuse behavior interval columns; `source_path` instead of / in addition to `video_path` in meta |
| `aggregate.py` | Stitch same-day segments; merge focus intervals across file splits |
| `pipeline.py` | Catalog rows → day detect → store |
| `store.py` | `output/interaction_events/days/<date>/{intervals,timeseries,events}.parquet` + SQLite `interaction_results` / `interaction_days` (mirror `behavior_results`) |

**v1 detectors** (pure pandas on event tables):

1. **`app_focus`** — intervals between consecutive `focus_changed` (label = process or window title; end at next focus / session_stop)
2. **`window_lifecycle`** — short/point intervals for open/close/minimize/restore
3. **`ui_actions`** — `control_invoked` / `menu_opened` / `file_path` as point events
4. **`switch_rate`** — focus-switches-per-minute timeseries + `rapid_switching` intervals (thresholded hysteresis; parallel to screen “frustration” heuristics)

CLI: `pho-interaction-events` (`--day`, `--since/--until`, `--force`, `--list-detectors`), entry in `pyproject.toml`.

Service/UI (same pattern as behavior):

- `OfflineDataManagerService.compute_interaction_days` / `interaction_status` / `load_interaction_day`
- Day detail **Interaction** button + status chip
- Optional batch step in `run_batch_pipeline.py`

## 3. Live + XDF timeline (pyPhoTimeline + PhoPyMNEHelper)

**Recognition**

- Add `LabRecorderXDF._is_interaction_stream(stream_type, stream_name)` → true for name `InteractionEvents` and/or type `Events`
- Call it from:
  - [`build_live_datasources_for_stream_info`](pyPhoTimeline/pypho_timeline/rendering/datasources/specific/lsl.py) (~1713+)
  - [`stream_to_datasources.py`](pyPhoTimeline/pypho_timeline/rendering/datasources/stream_to_datasources.py) offline XDF branch (~419)

**Live track**

- New `LiveInteractionEventsTrackDatasource` (or subclass of log track) that:
  - Accepts 2-channel string samples
  - Displays summary text; parses JSON metadata for `event_type` → color / legend
  - Uses LSL timestamps → unix like other live tracks
- Register in live discovery so running `interaction-events` + `main_live_timeline` shows the track without allowlist hacks

**Offline day tracks (JSONL pipeline)**

- New `pypho_timeline/rendering/datasources/specific/interaction.py` mirroring [`behavior.py`](pyPhoTimeline/pypho_timeline/rendering/datasources/specific/behavior.py): interval track + optional switch-rate line track
- Wire `interaction_root` through [`timeline_handoff.py`](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/analysis/timeline_handoff.py) and `TimelineBuilder.add_interaction_tracks_for_datasources` (same auto-add pattern as behavior)

**Offline XDF track**

- When an XDF contains `InteractionEvents`, build an interval/log datasource (reuse log detail renderer; prefer channel-0 summary, enrich from channel-1 JSON when present)

## 4. Tests

- PhoOffline: synthetic JSONL → parse → each detector → day stitch across `_seg001`/`_seg002` → store round-trip; catalog discover of a temp `interaction_*.jsonl`
- pyPhoTimeline: `_is_interaction_stream` + `build_live_datasources_for_stream_info` with a fake 2-ch string StreamInfo
- Skip any Windows WinEvent capture tests (already covered in continuous_video_recorder)

## Key files to touch

- PhoOffline: `media_modalities.py`, `media_sources.yaml`, `media_catalog.py`, new `interaction_events/` package, `service.py`, `day_detail.py`, `main_window.py`, `timeline_handoff.py`, `pyproject.toml`
- PhoPyMNEHelper: `xdf_files.py` (`_is_interaction_stream`)
- pyPhoTimeline: `lsl.py`, `stream_to_datasources.py`, new `specific/interaction.py`, `timeline_builder.py`
