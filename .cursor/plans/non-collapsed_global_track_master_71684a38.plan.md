---
name: Non-collapsed global track master
overview: Elect the first non-collapsed TO_GLOBAL_DATA track as the X-link master and automatically re-elect whenever a track is added, collapsed/expanded, closed, or switches sync mode.
todos:
  - id: relink-helper
    content: Track per-widget sync_mode and implement relink_global_synced_tracks in SpecificDockWidgetMixin
    status: completed
  - id: wire-triggers
    content: Wire relink on add, sigCollapseClicked, sigClosed/remove_track_and_dock, and sync-mode toggle
    status: completed
  - id: tests
    content: Add tests/test_global_track_master.py and run existing X-link/live viewport tests
    status: completed
isProject: false
---

# Non-collapsed global track master

In [`specific_dock_widget_mixin.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\docking\specific_dock_widget_mixin.py) (lines 142–172), `add_new_embedded_pyqtgraph_render_plot_widget` currently picks the first widget in `self.ui.matplotlib_view_widgets` as the `TO_GLOBAL_DATA` X-link master and links every subsequent track to it once. It does not filter out `NO_SYNC`/`TO_WINDOW` widgets, does not skip collapsed docks, and never re-elects when the master is collapsed, closed, or switched out of `TO_GLOBAL_DATA`. Because [`track_rendering_mixin.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\mixins\track_rendering_mixin.py) (line 300) only lets the unlinked master emit `window_scrolled` and collapsed docks have stale ViewBox widths ([`track_renderer.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\graphics\track_renderer.py) line 1143), collapsing the first track leaves all global-synced tracks anchored to a collapsed dock.

## Architecture

```mermaid
flowchart LR
    Events["Add / Collapse / Expand / Close / SyncModeChange"] --> Relink["relink_global_synced_tracks()"]
    Relink --> Filter["Filter primary TO_GLOBAL_DATA tracks with attached docks"]
    Filter --> Pick["First dock with contentsHidden == False (fallback: first)"]
    Pick --> Check{"Master changed or any link stale?"}
    Check -->|No| Done[No-op]
    Check -->|Yes| Rewire["Capture X-range, unlink new master, apply range, setXLink on all others"]
```

## Changes

1. **Track per-widget sync mode and add `relink_global_synced_tracks`** — [`pypho_timeline/docking/specific_dock_widget_mixin.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\docking\specific_dock_widget_mixin.py)
   - Store `self.ui.track_sync_modes: Dict[str, SynchronizedPlotMode]` (initialized lazily via helper/dict check if not yet present on `self.ui`) and update it in `sync_matplotlib_render_plot_widget(identifier, sync_mode)`.
   - Add `relink_global_synced_tracks(self, *, exclude_name: Optional[str] = None) -> Optional[str]` (guarded against re-entrancy via `self._relinking_global_master`):
     - Collect candidate `(name, plot_item, dock)` entries in `self.ui.matplotlib_v`
     - `iew_widgets` insertion order where:
       - `name != exclude_name`
       - recorded `sync_mode == SynchronizedPlotMode.TO_GLOBAL_DATA`
       - `get_track_window_sync_group(name) == 'primary'` (when that method exists, so compare-column tracks are excluded)
       - `plot_item` and its `ViewBox` are non-`None` and alive
       - `dock = dock_container.find_display_dock(identifier=name)` is non-`None` (if `dock_container` is absent, treat as attached and non-collapsed).
     - Pick the first candidate with `not bool(getattr(dock, 'contentsHidden', False))`; if all candidates are collapsed, fall back to the first candidate so they remain mutually linked until one is expanded.
     - Short-circuit if the chosen master is already unlinked (`vb.linkedView(pg.ViewBox.XAxis) is None`) and every other candidate is already linked to the master's `ViewBox`.
     - Otherwise, snapshot `[x0, x1]` from the previously unlinked master's `ViewBox` (falling back to the first finite non-empty candidate range), call `master_plot.setXLink(None)`, link every other candidate via `other_plot.setXLink(master_plot)` (first unlinking if needed), and restore `[x0, x1]` on `master_vb.setXRange(x0, x1, padding=0)` when finite and `x1 > x0`.
   - Store `self.ui.global_track_master_name = master_name` (or `None` when no candidates remain).
2. **Wire all lifecycle triggers** — [`pypho_timeline/docking/specific_dock_widget_mixin.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\docking\specific_dock_widget_mixin.py) and [`pypho_timeline/widgets/simple_timeline_widget.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\simple_timeline_widget.py)
   - **On add:** Replace the inline lines 142–172 in `add_new_embedded_pyqtgraph_render_plot_widget` with a call to `self.relink_global_synced_tracks()` (only when `sync_mode == SynchronizedPlotMode.TO_GLOBAL_DATA`).
   - **On collapse / expand:** When creating `dDisplayItem` in `add_new_embedded_pyqtgraph_render_plot_widget`, connect `dDisplayItem.sigCollapseClicked` to `lambda _dock=None: self.relink_global_synced_tracks()`. (`Dock.perform_programmatic_collapse` already emits `sigCollapseClicked` by default, so `_collapse_docks_if_present` triggers it automatically.)
   - **On dock close / remove:** Connect `dDisplayItem.sigClosed` to pop `name` from `self.ui.track_sync_modes` and call `self.relink_global_synced_tracks(exclude_name=name)`. Also pop `name` from `track_sync_modes` and call `relink_global_synced_tracks()` in `SimpleTimelineWidget.remove_track_and_dock` (around line 2114).
   - **On sync-mode toggle:** In `sync_matplotlib_render_plot_widget`, when a track leaves `TO_GLOBAL_DATA` (switching to `NO_SYNC` or `TO_WINDOW`), unlink its X-axis (`plot_item.setXLink(None)`) and call `self.relink_global_synced_tracks()`; when a track enters `TO_GLOBAL_DATA`, call `self.relink_global_synced_tracks()`.
3. **Tests** — new [`tests/test_global_track_master.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\tests\test_global_track_master.py) in `pyPhoTimeline`
   - Adding 3 `TO_GLOBAL_DATA` tracks selects track 0 as master (tracks 1 and 2 X-linked to track 0).
   - Collapsing track 0 promotes track 1 to master (track 0 and track 2 X-linked to track 1) while preserving the active X-range.
   - Expanding track 0 promotes track 0 back to master (first non-collapsed).
   - Collapsing all tracks falls back to track 0 without unlinking; expanding track 2 promotes track 2.
   - Switching the master to `NO_SYNC` unlinks it and promotes the next non-collapsed `TO_GLOBAL_DATA` track.
   - Closing/removing the master promotes the next non-collapsed track.
   - Re-run `tests/test_live_viewport_default.py` and `tests/test_hidden_xlink_range.py` to confirm live downgrade and hidden X-link behavior stay intact.