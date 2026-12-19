---
name: Overview gesture gate
overview: The offline launch script scrolls because the overview minimap’s region is wired like a synchronized plot. A startup view change is treated as a user drag and calls zoom. Only a real drag of that region should move the plots.
todos:
  - id: gesture-gate
    content: Emit overview sigViewportChanged only after a non-programmatic region drag
    status: completed
  - id: startup-test
    content: Assert rebuild plus processEvents does not zoom, and a real drag still commits once
    status: completed
isProject: false
---

# Gate overview zooms on a real drag

[scripts/launch_offline_timeline.bat](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\scripts\launch_offline_timeline.bat) only runs `uv run python main_offline_timeline.py`. There is no handoff `--start`/`--end`. The timeline still builds the overview strip, and that strip is what moves the plots.

## What the refactor did

The minimap in [timeline_overview_strip.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\timeline_overview_strip.py) used to be a full-session picture with a shaded region. Its plot does not pan with the window. After the refactor, [add_timeline_overview_strip](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\simple_timeline_widget.py) treats every `sigViewportChanged` as a plot zoom:

```python
strip.sigViewportChanged.connect(_on_overview_viewport_changed)
# ...
self.zoom_to_time_range(x0, x1, padding_frac=0.0)
```

On launch the region is created at `(0, 1)`. `rebuild` then `setXRange` / `setLimits` the strip to the loaded session (Unix seconds). pyqtgraph’s `LinearRegionItem.setRegion` calls `lineMoveFinished()`, and that signal can arrive on a later event-loop turn, after `_updating_from_timeline` has already been cleared. The handler sees a fake commit, often a 1-second span shoved to the edge of the new limits, and zooms the plots. `window_scrolled` moves the region again, which commits again.

```mermaid
flowchart LR
  rebuild["rebuild setXRange to full session"] --> finished["deferred sigRegionChangeFinished"]
  finished --> zoom["zoom_to_time_range"]
  zoom --> scrolled["window_scrolled"]
  scrolled --> region["set_viewport"]
  region --> finished
```

## Fix

In `TimelineOverviewStrip`, remember a user gesture only when `sigRegionChanged` runs while `_updating_from_timeline` is false. Emit `sigViewportChanged` from `sigRegionChangeFinished` only if that gesture flag is set, then clear it.

- `set_viewport`, `rebuild`’s `setXRange` / `setLimits`, and the clamp inside `_read_clamp_emit_viewport` stay programmatic. They must not set the gesture flag.
- A `sigRegionChangeFinished` that shows up after the timer clears the programmatic guard still does not zoom, because no user `sigRegionChanged` preceded it.
- `window_scrolled` still calls `set_viewport` so the shaded band follows the plots. It does not call `setXRange` on the minimap.
- The existing handler keeps `zoom_to_time_range(..., padding_frac=0.0)` for an actual commit. Live `sigViewportLiveChanged` stays unconnected.

## Check

Extend [tests/test_handoff_zoom.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\tests\test_handoff_zoom.py): after `rebuild` to a Unix span and `processEvents`, `sigViewportChanged` is empty and `zoom_to_time_range` was not called. A live region signal followed by `sigRegionChangeFinished` still emits one commit. `uv run pytest tests/test_handoff_zoom.py tests/test_offline_cold_start.py tests/test_overview_strip_height.py -q`.
