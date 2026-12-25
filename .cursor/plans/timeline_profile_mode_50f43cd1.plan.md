---
name: Timeline profile mode
overview: "Add an opt-in profile mode to the offline timeline that records real interactive use: GUI-thread hangs with stacks, input-event delay, and named timings for adding sessions from the offline window. It does not change the load path."
todos:
  - id: profiler-core
    content: "Add InteractiveProfiler: heartbeat stalls, background stack sampler, input-event lag, JSONL + summary.txt, no-op when off"
    status: completed
  - id: wire-timeline
    content: Wire --profile, PHO_TIMELINE_PROFILE, and Ctrl+Alt+P; add named spans on IPC, worker hydrate/resolve/raw, and GUI apply/overview
    status: completed
  - id: podm-handoff-line
    content: When the env var is set, log PODM handoff ack time, session count, and ipc vs spawned
    status: completed
  - id: tests
    content: Unit-test stall clustering and a GUI-thread sleep stall; cover the PODM log line
    status: completed
isProject: false
---

# Timeline profile mode

Adding 30+ `.xdf` sessions from the offline window is an IPC handoff into the already-running timeline (`show_sessions` → worker `load_xdf_bundles_off_thread` → GUI `apply_loaded_xdf_bundles_on_ui_thread`). There is no hang detector on that path today. This step only adds a recorder so a real "Open in Timeline" click produces a report that says whether the GUI thread was blocked, for how long, and which stack was running. Speed changes wait until that report exists.

The recorder uses the standard library only (`time.perf_counter`, `sys._current_frames`, `traceback`). [viztracer](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pyproject.toml) stays unused: a tracing profiler would itself add jank.

## How you turn it on

- **Already-running timeline:** `Ctrl+Alt+P` toggles recording. The window title gains a `[profile]` prefix and the status bar shows the log folder. Do the offline-window add while this is on, then press the shortcut again (or just leave it on: each finished add writes a summary).
- **Cold start / next launch:** `uv run python main_offline_timeline.py --profile`, or set `PHO_TIMELINE_PROFILE=1` before launching. PODM's child env in [`_build_clean_child_env`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\analysis\timeline_handoff.py) already copies `os.environ`, so the variable reaches a spawned timeline. A timeline that is already running only picks it up via the shortcut.

Off by default. With the flag off, span helpers return immediately and no timer or sampler thread is started.

## What it records

```mermaid
sequenceDiagram
    participant User
    participant TimelineGUI
    participant Sampler
    participant Worker
    User->>TimelineGUI: Ctrl+Alt+P
    TimelineGUI->>Sampler: start heartbeat plus stack sampler
    User->>TimelineGUI: Open 30 sessions via IPC
    TimelineGUI->>Worker: load bundles
    Sampler->>Sampler: sample GUI stack while heartbeat is late
    Worker->>TimelineGUI: apply tracks
    Sampler->>Sampler: append stall and write summary
```

1. **GUI stall sampler (the hang detector).** A `QTimer` on the Qt thread expects to fire every 50 ms. A daemon thread samples `sys._current_frames()` about every 20 ms into a short ring buffer, only while recording. When the timer finally runs late by 50 ms or more, the samples from that gap are clustered into one stall: duration, thread (GUI vs worker), the stack that dominated the samples, and any open named span. A late timer cannot see the stack itself; the other thread can, which is what makes this attribute a freeze instead of only timing it.
2. **Input lag.** An application event filter on mouse press/release, wheel, and key press compares `QInputEvent.timestamp()` to `perf_counter` after a one-time calibration. Events delivered more than 40 ms after the OS timestamp are logged and tied to the stall that was in progress. Mouse-move is ignored so panning does not flood the log.
3. **Named spans** (wall clock, thread name, session count / mode). No-op when recording is off. Sites, without changing control flow:
   - [`OfflineTimelineCommandServer._pump_show_session_queue`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\offline_command_server.py) until the async finish callback: `ipc.show_sessions` (count, mode).
   - [`TimelineBuilder.load_xdf_bundles_off_thread`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\timeline_builder.py): `worker.bundle_resolve`, `worker.hydrate`, and `worker.raw_xdf` on the uncached parse fallback. Also note `n_desired` vs `n_new`, because append currently reloads `existing ∪ requested` (line 663).
   - [`apply_loaded_xdf_bundles_on_ui_thread`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\timeline_builder.py): `ui.sync_tracks`, `ui.behavior_tracks`, `ui.interaction_tracks`, `ui.binge_tracks`.
   - Overview-strip rebuild (`_rebuild_timeline_overview_strip` in [`MainTimelineWindow.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\TimelineWindow\MainTimelineWindow.py)): `ui.overview_strip`.

    Stacks still name the inner function (for example `TrackRenderer.set_datasource`) even where we do not add a span. Spans only label which phase the hang sat inside, so a long HDF5 read on the worker is not reported as input lag.
4. **PODM handoff line.** When `PHO_TIMELINE_PROFILE=1`, [`open_sessions_in_timeline`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\analysis\timeline_handoff.py) appends one line: session count, mode, milliseconds until the timeline acks, and `ipc` vs `spawned`. The ack is sent before the load ([`offline_command_server.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\offline_command_server.py) around the queued reply), so this number staying small means the offline window itself was not the freeze.

## Report

Folder: `%TEMP%\pypho_timeline_profile\<YYYYMMDD_HHMMSS>\`

- `events.jsonl` — appended as spans, stalls, and late inputs happen (so a kill mid-hang still keeps earlier events).
- `summary.txt` — rewritten when recording stops and after each finished `ipc.show_sessions`. Ranked GUI stalls with the dominant stack and overlapping span, worker time that did not block input, late input events, and one cause line, for example: `Largest GUI stall 4.1s in ui.sync_tracks; 72% of samples in TrackRenderer.set_datasource`.

The status bar shows the latest stall duration and the summary path. Copy-paste launch stays:

```powershell
$env:PHO_TIMELINE_PROFILE = "1"
uv run python main_offline_timeline.py
```

Then in the offline window, open a day of sessions. Read `summary.txt` in the newest folder under `%TEMP%\pypho_timeline_profile`.

## Tests

New `tests/test_interactive_profile.py` in pyPhoTimeline:

- Span and stall clustering from injected samples (no Qt): a 200 ms gap whose frames sit in a fake `set_datasource` becomes one stall naming that frame, and worker-thread samples are not labeled as input lag.
- One Qt test: start the profiler, `time.sleep` on the GUI thread past the stall threshold, process events, and assert the summary names that sleep frame.

A small PODM test asserts the handoff log line is absent unless the env var is set, and present (with count and elapsed) when it is, using the existing socket fake if [`tests/test_timeline_multi_session_handoff.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\tests\test_timeline_multi_session_handoff.py) already has one; otherwise skip the socket and unit-test only the timing log helper.