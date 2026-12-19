---
name: Revert overview widget
overview: Restore the overview minimap to the embedded widget from before it was wired like a synchronized track, so it cannot move the timeline window.
todos:
  - id: restore-embedded-overview
    content: Restore timeline_overview_strip.py and the overview methods in simple_timeline_widget.py from the pre-sync revision
    status: completed
  - id: fix-overview-tests
    content: Update overview tests and confirm a region change does not zoom
    status: completed
isProject: false
---

# Revert the overview to the embedded minimap

The current strip in [timeline_overview_strip.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\timeline_overview_strip.py) is still tied into the timeline: [add_timeline_overview_strip](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\simple_timeline_widget.py) connects `window_scrolled` to `strip.set_viewport`, and `rebuild` calls `setXRange` / `setLimits` on a region that starts at `(0, 1)`. That is the track-style coupling. Disconnecting `sigViewportChanged` from `zoom_to_time_range` did not remove it.

## Restore

In pyPhoTimeline, find the last revision of these two files where the overview is an embedded minimap and is not a synchronized track (`git log -S "window_scrolled.connect(strip.set_viewport)"` and `git log -- pypho_timeline/widgets/timeline_overview_strip.py`). Restore only:

- [pypho_timeline/widgets/timeline_overview_strip.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\timeline_overview_strip.py)
- the overview methods in [pypho_timeline/widgets/simple_timeline_widget.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\simple_timeline_widget.py) (`add_timeline_overview_strip` through `_rebuild_timeline_overview_strip`)

Leave the console spawn, dock relayout, historical-scan, and handoff-zoom changes in place.

After the restore, the strip must match that older contract:

- Its own plot shows the full session and is not X-linked and does not receive `on_window_changed`.
- `window_scrolled` is not connected to the strip.
- `sigViewportChanged` and `sigViewportLiveChanged` are not connected to `zoom_to_time_range` or `apply_active_window_from_plot_x`.
- The shaded region is positioned from the active window inside rebuild, with region signals blocked.

Drop the gesture-latch and programmatic-generation code added on top of the current strip. Adjust [tests/test_handoff_zoom.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\tests\test_handoff_zoom.py) so it expects the restored widget: rebuild and a region change do not call `zoom_to_time_range`. Run `uv run pytest tests/test_handoff_zoom.py tests/test_overview_strip_height.py tests/test_offline_cold_start.py -q`.
