---
name: Timeline zoom and console
overview: Stop the post-load viewport from fighting itself when PODM opens pyPhoTimeline, and stop the cold-start from leaving an empty python.exe console.
todos:
  - id: zoom-once
    content: Zoom cold-start and IPC loads to loaded XDF bounds; ignore catalog start/end unless they overlap
    status: completed
  - id: stop-feedback
    content: Keep programmatic zoom from re-entering via X-link, window_scrolled, and calendar start-only scroll; sync overview region once
    status: completed
  - id: relayout-docks
    content: Recompute dock splitter sizes after the dock area has a real height, then one viewport update
    status: completed
  - id: hide-console
    content: Spawn timeline with pythonw and CREATE_NO_WINDOW; update handoff tests
    status: completed
  - id: hist-off-thread
    content: Move historical-session directory scan off the GUI thread during cold start
    status: completed
isProject: false
---

# Fix timeline zoom fight and empty console

Button launch already builds the tracks (second pair of screenshots). After that, the viewport keeps moving: the overview stays on the real session (about 1:20p–1:30p) while the linked plots jump to a different, wider range (about 4:35p–5:05p) and the waveforms only fill part of it. The first blank frame is that same window before the docks get a real height. The black window is the timeline’s `python.exe`, with stdout sent to the log so the console stays empty.

## Why the viewport glitches

Cold start fits the plots to the loaded XDF span inside [`build_from_datasources`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\timeline_builder.py), then [`_on_cold_start_loaded`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\main_offline_timeline.py) zooms again when a single file was launched with `--start` / `--end`:

```347:354:c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\main_offline_timeline.py
                if cli_xdf_paths and main_window is not None and (args.start is not None or args.end is not None) and len(cli_xdf_paths) == 1 and hasattr(main_window, "_zoom_timeline_range"):
                    start_ts = main_window._coerce_time_bound(args.start) if hasattr(main_window, "_coerce_time_bound") else None
                    end_ts = main_window._coerce_time_bound(args.end) if hasattr(main_window, "_coerce_time_bound") else None
                    if start_ts is not None and end_ts is not None:
                        main_window._zoom_timeline_range(start_ts, end_ts)
```

Those CLI times come from the catalog `recording_datetime` (filename wall-clock). Plot and overview x values come from the XDF (real UTC, drawn in `America/Detroit`). The second zoom lands off the samples, so the plots go blank, then something pulls them partway back.

That pull is a feedback loop:

- Offline tracks are `TO_GLOBAL_DATA` and X-linked in [`sync_matplotlib_render_plot_widget`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\docking\specific_dock_widget_mixin.py). One `setXRange` moves every plot.
- Each ViewBox `sigRangeChanged` handler in [`track_rendering_mixin.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\mixins\track_rendering_mixin.py) calls `apply_active_window_from_plot_x(..., block_signals=False)`, which emits `window_scrolled` again.
- The calendar is wired as `sigWindowChanged -> simulate_window_scroll(start)` in [`add_calendar_navigator`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\simple_timeline_widget.py). `simulate_window_scroll` ignores the emitted end and rebuilds it from the previous duration, so each pass changes the span.
- [`VContainer.updateStretch`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\EXTERNAL\pyqtgraph\dockarea\Container.py) does `setSizes` from `self.height()`. Tracks are inserted after `show()`, while that height is still 0, so every dock is given size 0 until a later resize (a screenshot does that). That is the empty gray client area in the first screenshot.

```mermaid
flowchart TD
  fit[Fit plots to XDF span]
  catalog[Zoom to catalog start/end]
  xlink[X-linked sigRangeChanged]
  emit[window_scrolled]
  cal[Calendar simulate_window_scroll start only]
  fit --> catalog --> xlink --> emit --> cal --> xlink
```

## Changes

1. **Zoom once to the loaded session, not the catalog clock.** In `_on_cold_start_loaded` and the IPC path [`show_sessions`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\TimelineWindow\MainTimelineWindow.py) / [`_on_xdf_batch_worker_finished`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\TimelineWindow\MainTimelineWindow.py), zoom to `target_bounds` from the loaded datasources. Use catalog `--start`/`--end` only when that interval overlaps `target_bounds`. Same rule for one file and for several.

2. **One programmatic zoom must not re-enter.** Hold `_applying_window_from_signal` for the whole `zoom_to_time_range` / linked `setXRange`, and do not emit `window_scrolled` from the ViewBox handler while that flag is set (the handler already returns early; the hole is ranges applied before the flag, and `simulate_window_scroll` after the calendar signal). Point the calendar at `zoom_to_time_range(start, end)` so both ends are kept. After that single zoom, sync the overview region with `set_viewport` (the `window_scrolled` connection is currently commented out).

3. **Relayout docks after they have a height.** At the end of `add_tracks_from_datasources`, schedule one shot that calls `topContainer.updateStretch()` once `NestedDockAreaWidget.area` height is non-zero, then one viewport update for the final range. No per-track 1ms timer storm on this first zoom.

4. **Stop the empty console.** In [`_popen_detached`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\analysis\timeline_handoff.py), drop `DETACHED_PROCESS` (Windows ignores `CREATE_NO_WINDOW` when it is set, and a console-subsystem `python.exe` with redirected stdout still opens a blank console titled with the exe path). Use `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP`, keep the breakaway-from-job retry, and `STARTF_USESHOWWINDOW` / `SW_HIDE`. Prefer `.venv\Scripts\pythonw.exe` when it exists. Update the two flag assertions in [`tests/test_timeline_multi_session_handoff.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\tests\test_timeline_multi_session_handoff.py).

5. **Do not scan the LabRecorder tree on the GUI thread during this zoom.** In `_on_cold_start_loaded`, the historical-session datasource scans `E:/Dropbox .../LabRecorderStudies` synchronously after the window is shown (`discovery` is None on a `--show-session` launch). Move that scan onto the existing thread-pool helper, same pattern as the video scan, so the first fitted frame can paint.

## Checks

- Handoff unit test: Windows flags include `CREATE_NO_WINDOW` and not `DETACHED_PROCESS`; breakaway retry still drops only the breakaway flag.
- A small timeline test: catalog bounds that do not overlap `target_bounds` do not move the view; overlapping bounds do; a programmatic zoom does not emit a second `window_scrolled`.
