---
name: Restore timeline launch
overview: Make the Offline Analysis Manager spawn a visible pyPhoTimeline again, and put back the overview-strip launch behavior that was rolled back while the scroll loop was being chased.
todos:
  - id: show-spawned-window
    content: Drop SW_HIDE from the manager spawn, unbuffer the child log, and showNormal the loading shell and timeline window.
    status: completed
  - id: restore-overview
    content: Restore the dedicated overview dock and the guarded viewport sync removed in the scroll-loop rollback. Do not collapse MOTION on a manager cold start.
    status: completed
  - id: tests
    content: Update handoff and overview tests and run them.
    status: completed
isProject: false
---

# Restore timeline launch from the offline manager

The scroll loop itself is fixed in `ViewBox.linkedViewChanged`: a hidden X-linked plot copies the range and does not rescale by its stale width. Two launch-path changes from that chase are still in the tree, and they are why Open in Timeline does not show a window.

The spawn log at `%TEMP%\pypho_timeline_offline.log` shows cold starts that build tracks (`added_timeline_idx`, `all_track_names`) and then nothing on screen. The 6:21p spawn only flushed the import logger line.

```mermaid
sequenceDiagram
    participant PODM as OfflineManager
    participant Child as pythonw
    participant Qt as FirstShowWindow
    PODM->>Child: Popen SW_HIDE plus CREATE_NO_WINDOW
    Child->>Qt: loading shell show
    Qt-->>Child: nCmdShow is SW_HIDE
    Note over Child: Event loop runs, tracks build, window stays hidden
```

## 1. Stop hiding the Qt window

In [`timeline_handoff.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\analysis\timeline_handoff.py) `_popen_detached`:

- Keep `pythonw.exe` when it exists, `CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW`, the breakaway-from-job retry, detached stdio, and the temp log. That is what removes the blank `python.exe` console.
- Remove `STARTUPINFO` / `STARTF_USESHOWWINDOW` / `SW_HIDE`. Qt uses that value as the process show command, so the first `QWidget.show()` of the loading shell and of the real timeline stays hidden. `raise_()` and `activateWindow()` do not unhide it.
- Set `PYTHONUNBUFFERED=1` on the child env so later prints reach `pypho_timeline_offline.log` immediately.

Update the two Windows assertions in [`tests/test_timeline_multi_session_handoff.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\tests\test_timeline_multi_session_handoff.py) that currently require `SW_HIDE`.

In [`show_loading_shell`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\timeline_builder.py) and [`create_new_timeline_window_from_widget`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\timeline_builder.py), call `showNormal()` before `raise_()` / `activateWindow()` so a window created under a hidden show-state still comes forward.

A timeline already running from an earlier hidden spawn still owns `pypho_timeline_offline`. A new click forwards into that hidden process and exits. After this change, quit those leftover `pythonw` timeline processes once so the next click cold-starts a visible window.

## 2. Put the overview strip back outside the track splitter

Commit `9aebda3` (`tried to rollback overview widget`) pulled the strip into the track dock stack, capped it at 40px, and disconnected it, as a scroll-loop attempt. Restore the pre-rollback behavior from that commit’s parent, without touching the ViewBox fix:

- Own `DockArea` on the timeline’s outer layout (`timeline_overview_dock_area`), not a dock inside `dynamic_docked_widget_container`. Height follows `required_height_px` (one row per track), and collapse shrinks the area to the title bar.
- `window_scrolled` → `set_viewport`, with `_updating_from_timeline` so a programmatic region move is not a user drag.
- Only a finished user drag (`sigViewportChanged`) calls `zoom_to_time_range(x0, x1, padding_frac=0)`. Skip that while follow-live is on, while `_applying_window_from_signal` is set, or while `_updating_from_timeline` is set.
- `drop_overview_strip_from_dock_state` when restoring a saved dock layout, so an old in-stack overview dock is not recreated inside the track splitter.
- Bring back `required_height_px`, the programmatic-region generation flag, and `drop_overview_strip_from_dock_state` on [`timeline_overview_strip.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\timeline_overview_strip.py).

Do not restore the second cold-start `_zoom_timeline_range` in [`main_offline_timeline.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\main_offline_timeline.py). `build_from_datasources` already fits the loaded span; IPC still zooms once through `choose_handoff_zoom_bounds`.

On the `--show-session` path, stop passing `MOTION_Epoc X Motion` in `dock_identifiers_to_collapse`. That list was added in `3dd02c1` while chasing the loop. Keep the log dock open for a manager handoff, and still collapse `IOGraph_IOGraph_Mouse` and `INTERACTION_InteractionEvents`. Leave the plain-launch default alone.

Drop the debug `print`s in `_on_calendar_window_changed`; they were added in the same scroll chase.

## 3. Tests

- Handoff: Windows flags still include `CREATE_NO_WINDOW` and not `DETACHED_PROCESS`; `startupinfo` is absent.
- Overview: strip parent is the outer dock area, not the track dock; `set_viewport` emits nothing; a user `sigViewportChanged` zooms once; the following `window_scrolled` does not zoom again.
- Run `uv run pytest tests/test_handoff_zoom.py tests/test_overview_strip_height.py tests/test_overview_strip_dock_placement.py -q` in pyPhoTimeline, and the handoff test in PhoOfflineEEGAnalysis.
