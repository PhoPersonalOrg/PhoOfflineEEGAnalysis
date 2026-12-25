---
name: Overview region loop
overview: Stop the overview strip from behaving like another synchronized plot. Its shaded region follows the timeline window, and only a finished user drag moves the plots, once.
todos:
  - id: minimap-contract
    content: Make set_viewport silent, and route only a finished user drag through one guarded zoom_to_time_range
    status: completed
  - id: one-emitter
    content: Let only the X-link master emit window_scrolled from plot range changes
    status: completed
  - id: skip-cold-zoom
    content: Skip the post-build zoom on a fresh single- or multi-file cold start
    status: completed
isProject: false
---

# Stop the overview region feedback loop

The overview strip in [timeline_overview_strip.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\timeline_overview_strip.py) is a minimap: the plot stays on the full session, and `CustomLinearRegionItem` is only the current window. Detail tracks are the synchronized plots (`SynchronizedPlotMode.TO_GLOBAL_DATA` plus `setXLink`). Treating the region as another one of those plots is what keeps updating the window after a single `.xdf` is already fitted.

## How it used to work

The strip docstring still states the old contract: connect only `sigViewportChanged` (drag finished), and do not couple every region move back into `set_viewport`. `set_viewport` is the plots-to-region direction and must not emit. A user commit is the only region-to-plots direction.

That two-way link was deliberately commented out in `add_timeline_overview_strip` because `window_scrolled` → `set_viewport` → `sigViewportChanged` → `apply_active_window_from_plot_x(..., False)` → `window_scrolled` loops. pyqtgraph's `LinearRegionItem.setRegion` always calls `lineMoveFinished()`, which emits `sigRegionChangeFinished`, so a programmatic region move is easy to mistake for a user drag.

The current wiring in [simple_timeline_widget.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\simple_timeline_widget.py) (~2226–2232) turned the region back into a synchronized participant:

- `window_scrolled` calls `strip.set_viewport`
- a finished region change calls `apply_active_window_from_plot_x(x0, x1, block_signals=True)`

`block_signals=True` avoids an immediate re-emit, but it still overwrites `_last_applied_plot_window_x0/x1` without moving the plots. Every X-linked track then runs `_on_plot_viewport_changed`, reads the unchanged view, sees a mismatch, and emits `window_scrolled` again. That is the zoom glitch, including on a single file that was already fitted.

```mermaid
flowchart LR
  plots["X-linked plots sigRangeChanged"] --> scrolled["window_scrolled"]
  scrolled --> region["set_viewport setRegion"]
  region --> commit["sigViewportChanged"]
  commit --> applied["apply_active_window block_signals True"]
  applied --> plots
```

## How it should work

- Overview x-range stays the full session inside `rebuild`. It is not X-linked and `window_scrolled` never calls `setXRange` on it.
- Plots to region: `window_scrolled` → `set_viewport`, with region signals blocked and an internal `_updating_from_timeline` flag so `setRegion`'s `lineMoveFinished` cannot emit `sigViewportChanged` or `sigViewportLiveChanged`. Identical bounds are a no-op.
- Region to plots: only a real user commit (`sigRegionChangeFinished`) calls `zoom_to_time_range(x0, x1, padding_frac=0)` while `_applying_window_from_signal` is held. Live `sigRegionChanged` stays unconnected.
- `_on_plot_viewport_changed` updates each track's viewport, but only the X-link master (`linkedView(0) is None`) may emit `window_scrolled`. Linked copies must not.

## Cold start

In [main_offline_timeline.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\main_offline_timeline.py) `_on_cold_start_loaded`, do not call `_zoom_timeline_range` when this process just built the window for those files. `build_from_datasources` already sets the window to the loaded span and `add_tracks_from_datasources` already `setXRange`s each plot. The overview rebuild places the region on that window. A second zoom is what starts the feedback. IPC into an already-open timeline still zooms once, through the existing `choose_handoff_zoom_bounds` path.

## Checks

- Extend [tests/test_handoff_zoom.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\tests\test_handoff_zoom.py) or a small overview test: `set_viewport` emits nothing; a synthetic `sigViewportChanged` zooms once and the following `window_scrolled` does not zoom again.
- `uv run pytest tests/test_handoff_zoom.py tests/test_offline_cold_start.py tests/test_overview_strip_height.py -q` in pyPhoTimeline.
