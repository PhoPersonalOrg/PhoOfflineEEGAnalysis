---
name: Manifold Browser widget
overview: Replace the single PC1-PC2 trajectory scatter in pyPhoTimeline with a multi-manifold Manifold Browser dock. Each manifold gets its own linked 2D or 3D panel with color-by options. Hovering, lassoing or brushing points links two ways with the timeline. Computation runs off the GUI thread, results are cached in HDF5, annotations go into a global SQLite database, and you can export the view with notes.
todos:
  - id: source-model
    content: "Add manifold_source.py: ManifoldSnapshot, ManifoldSource base, EEG/live/DataFrame adapters, adapter registry"
    status: completed
  - id: worker
    content: "Add compute_worker.py: QThreadPool worker that drops stale jobs and computes only the live tail; change the old controller so it no longer calls get_full_buffer_df on the GUI thread"
    status: completed
  - id: panels
    content: "Add ManifoldPanel2D/3D: colormap brush lookup table, point reduction, KD-tree hover, lasso/rect selection, trail, cursor; uv add PyOpenGL"
    status: completed
  - id: browser
    content: "Add ManifoldBrowserWidget: multi-source grid or tabs, axis/color-by/2D-3D controls, panels linked by time, QSettings persistence"
    status: completed
  - id: highlighter
    content: Add TimelineHighlighter plus a controller for two-way hover, viewport and selection linking and jump-to-time
    status: completed
  - id: cache
    content: Add feature_store/manifold_cache.py (HDF5, keyed by session_key + config fingerprint) and have apply_eeg_manifold_to_timeline check it first
    status: completed
  - id: annotations
    content: "Add the annotations package: SQLite AnnotationStore (global DB with env override), AnnotationSidebar, annotation overlays on panels and timeline, add_time_annotation API"
    status: completed
  - id: export
    content: "Add ManifoldExporter: PNG/SVG panels, composite image with notes, HTML report folder, annotation JSON/CSV"
    status: completed
  - id: integrate
    content: Add add_manifold_browser_dock to SimpleTimelineWidget, keep add_eeg_manifold_trajectory_dock as a wrapper, add the MainTimelineWindow action
    status: completed
  - id: tests
    content: Add tests for the annotation store, cache, selection math, and an offscreen browser performance + export test
    status: completed
isProject: false
---

# Manifold Browser for pyPhoTimeline

## What exists today
- [eeg_manifold_trajectory_widget.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\eeg_manifold_trajectory_widget.py) draws one PC1-vs-PC2 scatter. It builds a separate `pg.mkBrush` for every point, which gets slow with many points.
- [eeg_manifold_trajectory_controller.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\eeg_manifold_trajectory_controller.py) calls `manifold_ds.get_full_buffer_df()` on the GUI thread up to 4 times a second. For `LiveEEGManifoldTrackDatasource` (in `lsl.py`, around line 1524), each call recomputes the whole manifold from scratch. This is the main live slowdown and must be removed.
- `SimpleTimelineWidget.add_eeg_manifold_trajectory_dock` (around line 2382) and `apply_eeg_manifold_to_timeline` in `eeg_manifold_track.py` create one trajectory dock per manifold track.
- Pieces to reuse:
  - the `window_scrolled` and `sigHoverTimeChanged` signals and `simulate_window_scroll`
  - the SQLite pattern in `feature_store/catalog.py` and the paths in `feature_store/paths.py`
  - `EEGManifoldComputation.eeg_manifold_params_fingerprint` in PhoPyMNEHelper, as a cache key
  - the background-compute helper `MainTimelineWindow._on_add_eeg_manifold_track` uses (`busy_message=`)

## Architecture

```mermaid
flowchart LR
  Timeline[SimpleTimelineWidget] -->|"window_scrolled, sigHoverTimeChanged"| Controller[ManifoldBrowserController]
  Controller -->|"highlight regions, jump"| Highlighter[TimelineHighlighter]
  Highlighter --> Timeline
  Sources[ManifoldSource adapters] --> Worker[ManifoldComputeWorker QThreadPool]
  Worker --> Cache[ManifoldCache HDF5]
  Worker -->|"ManifoldSnapshot"| Controller
  Controller --> Browser[ManifoldBrowserWidget]
  Browser --> Panels["ManifoldPanel 2D or 3D x N"]
  Browser --> AnnPanel[AnnotationSidebar]
  AnnPanel --> AnnStore[AnnotationStore SQLite]
  Browser --> Exporter[ManifoldExporter]
```

New package: `pypho_timeline/widgets/manifold_browser/`

### 1. Data model and extensibility (requirement 3)
`manifold_source.py`:
- `ManifoldSnapshot` is an immutable dataclass holding:
  - `t` (float64 array)
  - `embedding` (an n-by-k array)
  - `component_names`
  - `color_channels` (a dict of name to array, e.g. quality or band power, plus any extra numeric columns)
  - `source_key`, `config_fingerprint`, `session_key` and `version`
- `ManifoldSource` is a base class with `key`, `label`, `is_live`, `snapshot_since(t_last)`, `full_snapshot()`, `config_fingerprint()` and `session_key()`.
- Adapters:
  - `EEGManifoldDatasourceSource` wraps `EEGManifoldTrackDatasource` (offline) and `LiveEEGManifoldTrackDatasource` (live).
  - `DataFrameManifoldSource` wraps any DataFrame with a `t` column plus component columns, so behavior-video or screen embeddings plug in later.
- A small `MANIFOLD_SOURCE_ADAPTERS` registry, keyed by datasource type, lets new datasource types register an adapter without touching the browser.

### 2. Performance (requirement 4)
`compute_worker.py`:
- `ManifoldComputeWorker` uses `QThreadPool`/`QRunnable` with one job slot per source. Results are tagged with a version number and the latest request wins, so stale jobs are dropped. Results come back to the GUI thread through a queued signal.
- Live mode computes only the new tail. It calls `compute_manifold_df_for_eeg_datasource(..., viewport_t_min=t_last - fit_history_sec - window_sec)`, appends the windows newer than `t_last`, and keeps a bounded ring of points (setting such as `max_live_points=20000`). This tail recompute only approximates a full refit, which matters for `incremental_pca`.
- Live updates are throttled (default 2 Hz) and paused for panels that are hidden or collapsed.

`manifold_panel.py` rendering rules:
- Use vectorized colors: precompute a 256-entry `QBrush` lookup table from a `pg.ColorMap`, then index it with the quantized color channel. Never call `mkBrush` per point.
- Above `max_display_points`, reduce the points shown (stride or random subsample, with recent points always kept). Hover and selection still work on the full data.
- Hover uses `scipy.spatial.cKDTree` on the screen-normalized coordinates of the shown points. It is rebuilt only when data or the view range changes, and hover events are rate-limited to about 30 Hz.
- Nothing in the browser calls `get_full_buffer_df()` on the GUI thread. The old controller is changed to use the worker as well.

### 3. Multiple manifolds, 3D view and color-by (requirement 1)
`manifold_browser_widget.py` contains `ManifoldBrowserWidget`:
- The toolbar has:
  - Add manifold: pick an existing manifold track, or open `AddEEGManifoldDialog` to compute a new configuration (e.g. UMAP or a different window/hop)
  - Layout: grid or tabs
  - Color-by: time, session, quality, annotation label, or any numeric color channel
  - Point size, trail length, 2D/3D toggle per panel
  - Export
- A grid of `ManifoldPanel`s, one per source. Each panel has its own choice of which components to plot (e.g. PC1-PC2, PC2-PC3), with a dropdown for the x, y and z axes.
- `ManifoldPanel2D` uses `pg.PlotWidget` and `ScatterPlotItem`, plus an optional fading trail (`PlotCurveItem` over the last N seconds) and the current-time cursor.
- `ManifoldPanel3D` uses `pyqtgraph.opengl.GLViewWidget` and `GLScatterPlotItem`. Its points are picked by projecting through the view matrix and using a KD-tree on the screen coordinates. This needs `uv add PyOpenGL`, which is a pure-Python wheel that works on both Windows x64 and macOS arm64.
- Linking between panels: hovering or selecting points in one panel highlights the same times in every other panel. Points are matched by nearest `t` using `np.searchsorted`, because the manifolds use different time grids.

### 4. Hover and selection linked to the timeline (requirement 2)
`timeline_highlighter.py` contains `TimelineHighlighter`. It owns one reusable set of `LinearRegionItem`s and `InfiniteLine`s per track plot and moves them instead of re-creating them.

Manifold to timeline:
- Hovering a point shows a vertical line at its `t` on all tracks, plus a tooltip with the 12-hour time and a/p suffix (e.g. `8:55a`) and the component values.
- Lasso, rectangle or radius selection turns the selected points' times into merged intervals (gap tolerance = `hop_sec * 2`). These appear as shaded regions on the timeline and as a list showing each interval's start, end and duration.
- Double-clicking a point or an interval jumps the timeline there with `simulate_window_scroll`.

Timeline to manifold:
- `sigHoverTimeChanged` highlights the nearest point in each panel.
- `window_scrolled` brightens the points inside the viewport and dims the rest (a "brush viewport" toggle).

### 5. Caching and saving results (requirement 5)
`pypho_timeline/feature_store/manifold_cache.py` contains `ManifoldCache`:
- Each result is an HDF5 file at `<store_root>/manifolds/<session_key>/<config_fingerprint>.h5`, holding `t`, `embedding`, the color channels, and attributes for config JSON, source fingerprint and schema version. `h5py` is already a dependency.
- `session_key` is the full XDF path plus its modification time, or the session's `meas_date`. Bare filenames collide because every FlutterEpocEEG file is named `recording.xdf`.
- The config fingerprint reuses `EEGManifoldComputation.eeg_manifold_params_fingerprint`.
- Offline: load from the cache when present; otherwise compute in the background and save.
- Live: "Save snapshot" writes the current ring buffer. Re-opening the session loads the cached results without recomputing.
- `apply_eeg_manifold_to_timeline` checks the cache before computing.

### 6. Annotations in a separate database (requirement 6)
New package `pypho_timeline/annotations/`. `store.py` contains `AnnotationStore`:
- One global SQLite file, `manifold_annotations.sqlite3`. It defaults to `<pyPhoTimeline>/data/annotations/`, and the `PYPHOTIMELINE_ANNOTATION_DB` environment variable overrides it.
- It uses the connect, schema and migration pattern from `feature_store/catalog.py`.
- Tables:
  - `annotations`: id, kind (`manifold_cluster`, `time_range` or `time_point`), session_key, source_key, config_fingerprint, label, note, tags_json, color, t_start, t_end, created_at, updated_at
  - `annotation_intervals`: annotation_id, t_start, t_end. A cluster can cover many separate time intervals.
  - `annotation_geometry`: annotation_id, component axes, polygon_json in embedding space, member_t blob
- Clusters are stored by member times, not point indices, so they survive recomputation and cache reloads.

`annotation_sidebar.py` contains `AnnotationSidebar`:
- A list filtered to the current session or source, with fields for label, tags and a multi-line note.
- Buttons to create an annotation from the current manifold selection, the timeline viewport, or the hovered time point.
- Buttons to delete, show or hide, and jump to an annotation.

Display: annotations appear as convex outlines or highlighted points on the matching panel (when the fingerprint matches; otherwise points are matched by time), and as labeled regions on the timeline through `TimelineHighlighter`, in a separate persistent layer.

The timeline also gets a public method `SimpleTimelineWidget.add_time_annotation(t_start, t_end, label, note)`, so other timeline code can create annotations directly.

### 7. Export with notes (requirement 7)
`export.py` contains `ManifoldExporter`:
- PNG or SVG export of each panel through pyqtgraph's `ImageExporter` and `SVGExporter`. 3D panels use `GLViewWidget.grabFramebuffer()`.
- A composite PNG: a grab of the browser and a timeline strip, with the title, config summary and selected annotation notes drawn underneath using `QPainter`.
- An HTML report folder: an `index.html` with the images, the annotation table (12-hour times), the config of each manifold, plus `annotations.json` and `annotations.csv`.
- Annotations can be exported to and imported from JSON, to move them between machines.

## Integration and compatibility
- `SimpleTimelineWidget` gets `add_manifold_browser_dock()`, a single-instance browser dock. Calling it again adds a source to the existing browser.
- `add_eeg_manifold_trajectory_dock` stays as a thin wrapper that calls `add_manifold_browser_dock(manifold_ds)`, so existing callers and `apply_eeg_manifold_to_timeline(add_trajectory_panel=True)` keep working.
- `EEGManifoldTrajectoryWidget` and its controller are kept but changed to use the worker, so the old widget stops running the expensive compute on the GUI thread.
- `MainTimelineWindow` gets a "Manifold Browser" action, which is enabled when at least one manifold track or EEG candidate exists.
- GUI state is saved and restored with `QSettings`: open sources, axes, color-by and layout.

## Tests (`pyPhoTimeline/tests/`)
- `test_manifold_annotation_store.py`: create, read, update and delete annotations; round-trip the multi-interval clusters; JSON import and export.
- `test_manifold_cache.py`: HDF5 round-trip; a cache hit when the fingerprint matches and a miss when it differs.
- `test_manifold_selection.py`: merging times into intervals; nearest-time mapping between panels; KD-tree hover lookup.
- `test_manifold_browser_offscreen.py`: with `QT_QPA_PLATFORM=offscreen`, build the browser with two synthetic `DataFrameManifoldSource`s (20k points each), check that live updates don't block the event loop (time how long the GUI thread spends per update), and run the PNG/HTML export.