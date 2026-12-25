---
name: Fix IOGraph XDF render
overview: Wire offline XDF `IOGraph_Mouse` into the existing IOGraph x/y-vs-t renderer (same as live/CSV), and stop mis-routing irregular Position samples into MNE Annotations.
todos:
  - id: iograph-stream-branch
    content: Add _is_iograph_stream branch + _build_iograph_detail_renderer in stream_to_datasources.py (IOGraph_* name, x/y vs t renderer, sensible downsample)
    status: completed
  - id: skip-iograph-annotations
    content: In perform_load_xdf_streams, skip fs==0 Annotations for _is_iograph_stream so 2-channel Position samples are not coerced to descriptions
    status: completed
  - id: verify-reload
    content: "Smoke-check: UNKNOWN_IOGraph_Mouse gone, x/y curves visible vs t, no Description ndim=2 traceback"
    status: completed
isProject: false
---

# Fix offline IOGraph track rendering

## Root causes

Two separate bugs; the first is why the track looks empty as `UNKNOWN_IOGraph_Mouse`.

1. **Missing modality branch** — Offline merge in [`stream_to_datasources.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\stream_to_datasources.py) handles MOTION / EEGQ / EEG / LOG, then falls through to `UNKNOWN_{stream_name}` with `IntervalPlotDetailRenderer`. That renderer plots **x vs y** (screen trajectory), not **x(t)/y(t)** on the shared Unix-time axis — curves land off-viewport even when the table shows `['t','x','y']`. Live LSL already uses `_is_iograph_stream` → `LiveIOGraphTrackDatasource`; the old live plan left offline XDF out of scope.

2. **MNE Annotations mis-route** (terminal noise) — In [`xdf_files.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\xdf_files.py) `perform_load_xdf_streams` (~941), any `fs == 0` stream is treated as Markers. IOGraph is irregular `cf_float32` with 2 channels `[x,y]`; `unwrap` leaves length-2 lists → `description` becomes 2D → `ValueError: Description must be a one dimensional array, got 2`. Caught per-stream, so load continues but IOGraph is dropped from MNE datasets.

```mermaid
flowchart TD
  xdf[XDF IOGraph_Mouse Position]
  detailedDf["detailed_df t,x,y OK"]
  unknown["UNKNOWN_ + IntervalPlot x vs y"]
  empty[Off time-axis / looks empty]
  annots["fs==0 Annotations path"]
  err["ValueError ndim=2"]
  xdf --> detailedDf --> unknown --> empty
  xdf --> annots --> err
```

## Approach

### 1. Classify offline XDF IOGraph like MOTION/EEGQ (primary)

In [`stream_to_datasources.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\stream_to_datasources.py), before the `UNKNOWN_` fallback (~420), add:

```python
elif LabRecorderXDF._is_iograph_stream(stream_type, stream_name):
    if has_valid_intervals and has_detailed_data:
        a_detail_renderer = _build_iograph_detail_renderer()
        datasource = IntervalProvidingTrackDatasource.from_multiple_sources(
            intervals_dfs=all_intervals_dfs, detailed_dfs=all_detailed_dfs,
            custom_datasource_name=f"IOGraph_{stream_name}",
            detail_renderer=a_detail_renderer,
            max_points_per_second=1000.0, enable_downsampling=True,
        )
```

Add `_build_iograph_detail_renderer()` next to `_build_eeg_quality_detail_renderer` / `_build_log_detail_renderer`, returning `IOGraphPsychomotorOverlayDetailRenderer` (already wraps `DataframePlotDetailRenderer(channel_names=["x","y"], normalize=False)` — two series vs `t`, same as MOTION-style multi-channel lines; psychomotor overlay only appears if those cols exist).

Reuse existing detector: `LabRecorderXDF._is_iograph_stream` (`POSITION` + `IOGraph_Mouse`).

### 2. Stop Annotations for IOGraph in MNE load (terminal error)

In [`xdf_files.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\xdf_files.py) `perform_load_xdf_streams` (~941), branch before the Markers path:

- If `_is_iograph_stream(stream_type, name)`: **skip** Annotations/`RawArray` for this stream (`continue` after optional debug log). Timeline already builds continuous `detailed_df` via pyxdf; IOGraph does not need MNE Annotations.
- Keep `fs == 0` Annotations only for true marker/log streams (or leave the existing `fs == 0` path for non-IOGraph irregular streams).

Do **not** stringify `[x,y]` into Annotation descriptions.

### 3. Quick verification

- Reload a session with `IOGraph_Mouse` in XDF: track name `IOGraph_IOGraph_Mouse` (or equivalent), detail shows green/blue **x** and **y** vs time.
- Terminal no longer prints the Annotations `ndim=2` traceback for that stream.
- No change to live LSL or CSV “Add IOGraph…” paths (already correct).

## Out of scope

- Psychomotor metrics on XDF-only mouse streams (no CSV processor).
- Forcing IOGraph into `mne.io.RawArray` with estimated sfreq.
- Motion visibility / label work from the separate motion-track plan.