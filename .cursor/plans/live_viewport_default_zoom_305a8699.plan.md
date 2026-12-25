---
name: Live viewport default zoom
overview: Fix live pyPhoTimeline so the default view stays a rolling ~60s window at the latest samples, instead of expanding to the full session span and leaving buffered data as a thin strip.
todos:
  - id: live-to-window
    content: Use TO_WINDOW for live datasources in add_tracks_from_datasources
    status: completed
  - id: follow-duration-lock
    content: Make follow/go_to_latest use configured spikes_window.window_duration; restore on Follow Live toggle
    status: completed
  - id: block-follow-plot-feedback
    content: Skip apply_active_window_from_plot_x while follow_live is on
    status: completed
  - id: flush-reassert-xrange
    content: In _flush_connection_update follow refresh path, call apply_active_window_xrange_to_primary_plots
    status: completed
  - id: live-dock-sync
    content: GFP/manifold live adds use TO_WINDOW when timeline has live connection
    status: completed
  - id: tests
    content: Add unit coverage for follow duration lock and live TO_WINDOW sync
    status: completed
isProject: false
---

# Fix live timeline default horizontal viewport

## Problem

After ~30 minutes live, the plot x-axis shows the **entire session** while only the rolling buffer (~5 min) or active window (~60s) has data, so waveforms fill a small fraction of the screen. Manual zoom works; the default/follow path does not.

## Root cause

```mermaid
flowchart TD
  add[add_tracks TO_GLOBAL_DATA] --> widen[ViewBox set to total_data session span]
  mid[Mid-session GFP/manifold TO_GLOBAL_DATA] --> xlink[XLink widens all tracks]
  widen --> feedback[sigRangeChanged apply_active_window_from_plot_x]
  xlink --> feedback
  feedback --> drift[active_window duration = session length]
  drift --> follow[go_to_latest preserves that duration]
  follow --> squeeze[Buffered data is a thin strip in a huge window]
```

1. Primary tracks are added with `SynchronizedPlotMode.TO_GLOBAL_DATA` in [`simple_timeline_widget.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\simple_timeline_widget.py) (~1807), which one-shots x-range to `total_data_*` and **does not** subscribe to `window_scrolled`.
2. Live flush in [`lsl.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\specific\lsl.py) keeps **monotonic** `total_data_start` for the whole session while ring buffers only hold `--buffer-seconds` (default 300s).
3. Once the ViewBox widens, [`_on_plot_viewport_changed`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\mixins\track_rendering_mixin.py) writes that span into `active_window_*`. [`go_to_latest_window`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\simple_timeline_widget.py) then preserves `active_end - active_start` (not `spikes_window.window_duration`), so follow keeps a session-long window forever.

Intended live default remains: `--window-seconds` (60s) end-aligned to latest samples, with Follow Live on.

## Fix (concrete)

### 1. Live primary tracks use `TO_WINDOW`

In `add_tracks_from_datasources`, choose sync mode from the datasource:

- live (`hasattr(datasource, 'live_timestamp')`) → `SynchronizedPlotMode.TO_WINDOW`
- offline → keep `TO_GLOBAL_DATA`

That reconnects plots to `window_scrolled` and initializes from `active_window_*` instead of full `total_data_*`.

### 2. Lock follow duration to configured `window_duration`

In `SimpleTimelineWidget`:

- Add a small helper that returns the configured duration from `spikes_window.window_duration` (timedelta → seconds when needed).
- Change `_target_window_start_go_latest` / follow scroll so that when a live connection has `follow_live`, the viewport end is `total_data_end` and start is `end - configured_duration` (clamped), **not** the possibly-drifted active span.
- On Follow Live re-enable (`_on_live_follow_toggled`), restore that configured duration then `go_to_latest_window()` + `apply_active_window_xrange_to_primary_plots()`.

### 3. Do not cement wide ViewBox while following

In `_on_plot_viewport_changed` / `apply_active_window_from_plot_x` path: if `_live_lsl_connection` exists and `follow_live` is True, skip updating `active_window_*` from plot x-range (still allow renderer `update_viewport` only if needed). Follow owns the window; pan/zoom for inspection requires Follow Live off (existing UX).

### 4. Re-assert plot x-range on live flush

In `LiveTimelineConnection._flush_connection_update`, when following and refreshing without a scroll (`TrackRenderingMixin_on_window_update` branch), also call `timeline.apply_active_window_xrange_to_primary_plots()` so ViewBoxes cannot silently drift wide.

### 5. Stop mid-session live docks from widening via `TO_GLOBAL_DATA`

When adding GFP / manifold docks on a live timeline, use `TO_WINDOW`:

- [`eeg.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\specific\eeg.py) GFP helpers
- [`MainTimelineWindow.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\TimelineWindow\MainTimelineWindow.py) GFP add
- [`eeg_manifold_track.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\specific\eeg_manifold_track.py)

Detect live via `getattr(timeline, '_live_lsl_connection', None) is not None` (or live datasource flag). Offline keeps `TO_GLOBAL_DATA`.

Leave overview strip on `TO_GLOBAL_DATA` (session minimap is fine). Do **not** change monotonic `total_data_*` merge in this pass — overview/calendar can still span the session; only the **primary plot viewport** should stay on the rolling window.

## Tests

Extend [`tests/test_lsl_datasource.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\tests\test_lsl_datasource.py) (or a small new live-viewport unit test) to cover:

- After simulated session growth (e.g. `total_data` span ≫ `window_duration`), follow/`go_to_latest` keeps active window duration ≈ configured 60s and end ≈ `total_data_end`.
- Live track add uses `TO_WINDOW` (connection present in `ui.connections`).
- While `follow_live`, a wide synthetic plot x-range does not expand `active_window` duration.

## Manual check

Run live timeline ~a few minutes (or inject advancing timestamps): default view should stay ~60s wide with data filling most of the width; overview may still show full session; turning Follow Live off still allows free zoom.