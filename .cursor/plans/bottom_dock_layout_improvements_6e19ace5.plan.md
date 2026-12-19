---
name: Bottom Dock Layout Improvements
overview: Hide the Playback dock unless a single recording is selected, make the Transcription Log dock span full width (even when Playback is also visible), and add a pop-out button on the Transcription Log title bar to open it in a separate resizable window.
todos:
  - id: playback-visibility
    content: Store self._playback_dock, hide it initially, and toggle visibility + waveform loading only on single-row selection (including proxy modelReset/rowsRemoved) in scripts/gui/main_window.py
    status: completed
  - id: log-full-width
    content: Set bottom dock corners and stack _log_dock vertically with _playback_dock via splitDockWidget so Transcription Log spans full width when running
    status: completed
  - id: log-titlebar
    content: Add custom title bar widget with pop-out and close buttons to _log_dock, plus matching QSS rules in scripts/gui/style.py
    status: completed
  - id: log-popout-window
    content: Implement reparenting pop-out window for self._log_text (removing/restoring 180px max height, Dock button, closeEvent handling, tray/quit cleanup, and _start_transcription raise)
    status: completed
  - id: tests
    content: Add tests/test_dock_layout.py and run it alongside tests/test_waveform_widget.py
    status: completed
isProject: false
---

# Bottom Dock Layout Improvements

## Diagnosis

In [scripts/gui/main_window.py](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/scripts/gui/main_window.py):

- `_build_playback_dock` adds the `Playback` `QDockWidget` to `Qt.DockWidgetArea.BottomDockWidgetArea` visible by default and does not retain a `self._playback_dock` reference.
- `_on_selection_changed` triggers `_show_waveform_for_path` whenever `len(selected_rows) >= 1` (including multi-selections), leaving Playback visible and loading a waveform during batch transcription.
- `_build_log_dock` also calls `addDockWidget(BottomDockWidgetArea, dock)`, which places `Transcription Log` **side-by-side** with `Playback`. The wide waveform widget claims most of the width and squeezes the log to a narrow strip.
- `self._log_text.setMaximumHeight(180)` caps the log height unconditionally, and `QDockWidget` features omit floating while [scripts/gui/style.py](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/scripts/gui/style.py) hides the default dock titlebar close icon (`titlebar-close-icon: none`).

## Planned Changes

### 1. Selection-driven Playback dock visibility
In [scripts/gui/main_window.py](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/scripts/gui/main_window.py):

- In `_build_playback_dock`, set `dock.setObjectName("playbackDock")`, store `self._playback_dock = dock`, and call `dock.hide()` initially (0 rows selected).
- In `_on_selection_changed`, check `single = len(selected_rows) == 1` (with a valid mapped `source_idx` and non-`None` `row_data`). Show `self._playback_dock` and call `_show_waveform_for_path` **only** when `single` is `True`; otherwise call `self._playback_dock.hide()` and skip loading the waveform.
- In `_connect_signals`, also connect `self._proxy.modelReset` and `self._proxy.rowsRemoved` to sync playback dock visibility (since Qt does not always emit `selectionChanged` when a model reset clears selection).
- Keep `_play_row` working if invoked directly while hidden by showing `self._playback_dock` when a single row is played.

### 2. Full-width Transcription Log when running
In [scripts/gui/main_window.py](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/scripts/gui/main_window.py):

- Ensure bottom dock corners belong to the bottom area (`self.setCorner(Qt.Corner.BottomLeftCorner, Qt.DockWidgetArea.BottomDockWidgetArea)` and `BottomRightCorner`) so bottom docks span under the right-hand sidebar.
- In `_build_log_dock`, stack `self._log_dock` vertically with `self._playback_dock` using `self.splitDockWidget(self._playback_dock, dock, Qt.Orientation.Vertical)` (matching how `_calendar_dock` and `_preview_dock` are stacked). This gives `Transcription Log` full width whether `Playback` is hidden (0 or 2+ rows selected) or visible (1 row selected while transcription runs).
- Keep `self._log_text.setMaximumHeight(180)` while docked, and set `self._log_text.setMaximumHeight(16777215)` when popped out so the separate window can be resized freely.

### 3. Pop-out button on the Transcription Log title bar
In [scripts/gui/main_window.py](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/scripts/gui/main_window.py) and [scripts/gui/style.py](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/scripts/gui/style.py):

- Build a custom `QWidget` title bar (`objectName="dockTitleBar"`) for `self._log_dock` via `dock.setTitleBarWidget(...)` containing:
  - `"Transcription Log"` `QLabel` on the left,
  - stretch,
  - compact pop-out `QToolButton` (`"↗"`, tooltip `"Pop out to separate window"`, `objectName="dockTitleBtn"`),
  - compact close `QToolButton` (`"×"`, tooltip `"Hide transcription log"`, `objectName="dockTitleBtn"`).
- Style `#dockTitleBar` and `#dockTitleBtn` in [scripts/gui/style.py](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/scripts/gui/style.py) to match the existing `QDockWidget::title` look (`_BG_MID`, `_BORDER`, `font-weight: 600`, subtle hover background).
- On pop-out, create (lazily, once per session to preserve size/position) a real modeless top-level `QWidget` window (`Qt.WindowType.Window`, title `"Transcription Log"`, standard minimize/maximize/close buttons, default size `900 x 420`) rather than a `Qt.Tool` floating dock so it does not stay forced above the main window and gets a taskbar entry:
  - Reparent the existing `self._log_text` (`QPlainTextEdit`) into the window's `QVBoxLayout` (preserving log contents and scroll position, with no duplicate output handling).
  - Include a compact `"↙ Dock"` button in a thin top bar (and intercept the window's close via `eventFilter` or a tiny private `_LogWindow(QWidget)` subclass) to return `self._log_text` to `self._log_dock` and restore `setMaximumHeight(180)`. On `×` close, keep `_log_dock` visible if transcription is currently running, and hidden if idle.
  - Hide `self._log_dock` while popped out so no empty bottom bar remains.
- Update `_start_transcription`: if the log is currently popped out, call `show()` and `raise_()` on the popped-out window instead of showing the empty dock; otherwise call `self._log_dock.show()`.
- Update `closeEvent`: hide the popped-out log window when minimizing to tray, and close/clean it up on full quit.

```mermaid
flowchart LR
    Docked["Log docked (maxHeight 180)"] -->|"Click pop-out"| Window["Separate QWidget window (unbounded height)"]
    Window -->|"Click Dock"| Docked
    Window -->|"Close window"| ReDock["Reparent back to dock (show if transcribing)"]
```

## Verification

- Add a concise unit test file [tests/test_dock_layout.py](c:/Users/pho/repos/EmotivEpoc/ACTIVE_DEV/whisper-timestamped/tests/test_dock_layout.py) (matching the headless `unittest` + `QApplication` pattern in `tests/test_parallel_scan.py`) covering:
  - Playback dock hidden at startup (0 selected), shown when 1 row is selected, hidden when 2+ rows are selected, and hidden after model reset.
  - Transcription log dock pops out into a separate top-level window (removing the 180px height cap and hiding the dock), preserves appended text, and re-docks cleanly (restoring the 180px height cap).
  - `_log_dock` and `_playback_dock` stay stacked vertically (both full-width).
- Run `uv run --extra gui python -m unittest tests/test_dock_layout.py` and existing `tests/test_waveform_widget.py` to confirm no regressions.
