---
name: Responsive timeline launch
overview: Keep the Offline Analysis Manager and the timeline loading window responsive while XDF sessions load, and start the timeline as a detached process so a crash or force-quit cannot take the offline app down with it.
todos:
  - id: detach-spawn
    content: Detach timeline Popen from the manager console and Windows job, with a temp log and a breakaway fallback.
    status: completed
  - id: async-handoff
    content: Run Offline Analysis Manager timeline handoff on its own QThread and guard processEvents to the GUI thread.
    status: completed
  - id: responsive-cold-start
    content: Enter the timeline event loop immediately, load XDFs on the existing worker, and update the loading label until tracks are built.
    status: completed
  - id: tests
    content: Cover detached spawn flags and cold-start completion ordering.
    status: completed
isProject: false
---

# Responsive, crash-isolated timeline launch

The “Loading N XDF session(s)…” window is the pyPhoTimeline cold start in [`main_offline_timeline.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\main_offline_timeline.py). It paints once, then [`TimelineBuilder.build_from_xdf_files`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\timeline_builder.py) reads XDFs and bundles on the GUI thread before `app.exec()`, so Windows marks that window Not Responding and the progress bar stops animating.

The Offline Analysis Manager click path in [`timeline_handoff.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\analysis\timeline_handoff.py) also blocks the manager’s GUI thread: `QLocalSocket.waitForConnected(1500)` up to 3 times (about 5 seconds), or about 21 seconds when a cold start is already in the 15-second grace window. The timeline is already a separate `subprocess.Popen`, but it inherits the manager’s console and Windows job. A crash or force-quit of that process (or of a bundle `ProcessPoolExecutor` worker) can then terminate the manager through the shared console or `JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION`.

```mermaid
sequenceDiagram
    participant PODM as OfflineManager
    participant Worker as HandoffThread
    participant TL as TimelineProcess
    participant Pool as LoadWorker
    PODM->>Worker: Open in Timeline
    PODM-->>PODM: status Opening timeline
    Worker->>TL: IPC or detached Popen
    Worker-->>PODM: ipc or spawned
    TL->>TL: show loading shell and app.exec
    TL->>Pool: load_xdf_bundles_off_thread
    Pool-->>TL: progress messages
    TL->>TL: build tracks then bind IPC
```

## 1. Detach the timeline process

In `spawn_offline_timeline_sessions`:

- Redirect the child’s stdin from `DEVNULL` and stdout/stderr to an append log under the temp directory (`pypho_timeline_offline.log`), then close the parent’s copy of that file. The child no longer shares the manager’s console handles.
- On Windows, pass `CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS | CREATE_BREAKAWAY_FROM_JOB`. If `CreateProcess` rejects breakaway (`OSError` / access denied), retry with the same flags minus `CREATE_BREAKAWAY_FROM_JOB`.
- On macOS/Linux, pass `start_new_session=True`.
- Keep the current scrubbed environment and argv. Do not wait on the `Popen` object.

A later force-quit or native crash then stays inside the timeline process. Bundle workers are children of that process, so they leave the manager’s job once breakaway succeeds.

## 2. Stop blocking the Offline Analysis Manager

[`PhoOfflineDataManagerWindow._on_open_sessions_in_timeline`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\ui\main_window.py) currently calls `service.open_sessions_in_timeline` on the GUI thread.

- Run that same synchronous function on a dedicated `QThread` owned by the window. Do not use `_run_job`; that slot is the compute-job lock and would disable the rest of the manager.
- Set the status bar to “Opening timeline…” immediately, and ignore another click until this handoff finishes.
- On completion, keep today’s status text and `QMessageBox` for `ipc_error` / exceptions.
- In `_wait_for_socket_response`, call `QApplication.processEvents()` only when the caller is on the GUI thread. The worker relies on `waitForConnected` / `waitForReadyRead`. The existing same-process test still runs on the GUI thread, so it keeps pumping events.

The socket API and return values (`ipc`, `spawned`, `ipc_error`) stay the same for [`tests/test_timeline_multi_session_handoff.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\tests\test_timeline_multi_session_handoff.py). Extend the spawn test so the fake `Popen` records `creationflags` / `start_new_session` and asserts stdin is not inherited. Branch the flag assertion on `sys.platform` so Windows and macOS both pass.

The legacy calendar in `CustomCalendarWidget.py` still calls the blocking function directly. This change does not move that button; the detached spawn still applies when it cold-starts a timeline.

## 3. Keep the loading window alive during the long read

In `main()` of [`main_offline_timeline.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\main_offline_timeline.py), after `show_loading_shell`:

- Enter `app.exec()` immediately. Leave `OfflineTimelineCommandServer` listening with handlers unbound, which already acks and queues `show_sessions` until `bind_handlers`.
- `QTimer.singleShot(0, ...)` starts the existing off-thread loader [`TimelineBuilder.load_xdf_bundles_off_thread`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\timeline_builder.py) through [`start_add_track_worker`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\TimelineWindow\async_add_track.py). That is the same loader later IPC merges use. `build_from_xdf_files` stays as the synchronous API for other callers and tests.
- Add an optional progress callback to the loader and to `_resolve_or_build_session_bundles`. Emit coarse text on a main-thread signal: “Checking cached bundles…”, “Building bundle k/N: filename…”, “Reading XDF k/N…”, “Preparing tracks…”. [`update_loading_shell_message`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\timeline_builder.py) updates the label and status bar. The running event loop repaints the indeterminate bar; the worker does not call `processEvents`.
- When the worker finishes, on the GUI thread call the existing `build_from_datasources` (this removes the shell and creates the real timeline), then `add_timeline_overview_strip`, `default_post_timeline_create_display_updates`, and the current post-setup in `main()` (hide extra axes, now-lines, historical-sessions track, deferred video scan). Then `command_server.bind_handlers` so queued IPC runs against a real timeline.
- If the load fails, leave the window open and show the error on the loading label. Closing the window uses the normal last-window quit and does not signal the manager.
- If the user closes the shell while the worker is still running, the completion slot checks the window is still open before building tracks.

Dock creation still happens on the GUI thread once the data is ready, so the window can hitch briefly at “Adding tracks…”. The long XDF/bundle wait is the part that stays responsive.

## 4. Tests

- PhoOfflineEEGAnalysis: spawn flags, detached stdio, and the GUI-thread `processEvents` guard. Existing IPC payload assertions stay.
- pyPhoTimeline: a Qt test that a stubbed `load_xdf_bundles_off_thread` is invoked from the worker and `build_from_datasources` runs only in the completion callback, with the loading label still present until that callback.
