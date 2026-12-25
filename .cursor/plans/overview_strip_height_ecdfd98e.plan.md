---
name: Overview strip height
overview: Move the interval overview out of the track splitter into its own dock, sized to one row per track, so the track stack can no longer squash it.
todos:
  - id: own-dock
    content: Host TimelineOverviewStrip in a dedicated DockArea in SimpleTimelineWidget's outer layout, not in the track DockArea
    status: completed
  - id: height-helper
    content: Size that dock from required_height_px (row height times track count plus axis chrome); drop the 40px cap
    status: completed
  - id: wire-rebuild
    content: Reapply dock height on overview rebuild, including collapse to the title bar and expand restore
    status: completed
  - id: tests
    content: Offscreen tests for own-dock parent, height formula, rebuild sizing, and collapse
    status: completed
isProject: false
---

# Move the overview strip into its own dock

The squished band in the screenshot is [`TimelineOverviewStrip`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\timeline_overview_strip.py). It is already a pyqtgraph `Dock`, but that dock is a sibling inside the track [`DockArea`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\simple_timeline_widget.py) (`ui.dynamic_docked_widget_container`), with the title bar hidden and height capped at 40px. The vertical splitter sizes children from stretch, so the track stack (the brown collapsed `IOGraph_IOGraph_Mouse` header sitting directly above it) takes the space and the overview rows overlap.

## Placement

Host the strip in a **separate** one-dock `DockArea`, inserted in `SimpleTimelineWidget.ui.layout` (the same outer column as the controls and the calendar), not in the track dock area.

- `position='bottom'` (builder default): place it immediately after `dynamic_docked_widget_container`, and before the calendar if that widget is already in the layout.
- `position='top'`: place it between the control row and the track dock area.
- Dock title `Overview`, title bar visible, close hidden, collapse kept. A visible title is what separates it from the track above it.
- Do not register it with `dynamic_docked_widget_container.add_display_dock`. `find_display_dock('timeline_overview_strip')` on the track area then returns nothing, so [`_adjust_dock_add_location_opts_for_overview_strip`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\docking\dynamic_dock_display_area.py) stays a no-op for normal track adds. Leave that helper and [`tests/test_overview_strip_dock_placement.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\tests\test_overview_strip_dock_placement.py) in place.

```mermaid
flowchart TB
  controls[Control row]
  tracks[Track DockArea]
  overview[Overview DockArea]
  calendar[Calendar if present]
  controls --> tracks --> overview --> calendar
```

The track splitter can no longer change the overview's height. `QVBoxLayout` honors the overview container's minimum and maximum height.

## Height

Drop `max_total_dock_height = 40` in [`add_timeline_overview_strip`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\simple_timeline_widget.py).

On `TimelineOverviewStrip`, `required_height_px(n_tracks)`:

- `n == 0`: `_row_height_px + 24`
- otherwise: `min(480, max(_row_height_px, _row_height_px * n + 28))`
- Do not clamp that value to the widget's current maximum height.

Set the **outer** overview container's minimum and maximum height to `required_height_px` plus the dock title-bar thickness. The strip itself fills that dock; clear any 40px maximum on the strip.

[`_rebuild_timeline_overview_strip`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\simple_timeline_widget.py) calls this again after `strip.rebuild(...)`, so adding or removing tracks resizes the overview dock.

Collapse shrinks the outer container to the title bar. Expand restores `required_height_px` plus the title bar. Wire that off the dock's existing collapse path (`hideContents` / `showContents`), not off the track splitter.

## Saved dock layouts

[`get_visual_config`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\simple_timeline_widget.py) saves the track `DockArea` state. Older files still name `timeline_overview_strip`. [`DockArea.restoreState`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\EXTERNAL\pyqtgraph\dockarea\DockArea.py) raises when a named dock is missing. Before restore, drop a `timeline_overview_strip` entry from `dock_state` so old visual configs still load. New saves simply omit it.

## Tests

Add [`tests/test_overview_strip_height.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\tests\test_overview_strip_height.py) with the offscreen `QApplication` pattern from [`tests/test_dock_collapse_space_redistribution.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\tests\test_dock_collapse_space_redistribution.py):

- `required_height_px(3)` is `88` at `row_height_px=20`; a large `n` stays at `480`.
- After the strip is added, its parent dock area is the outer overview container, and the track dock area does not contain `timeline_overview_strip`.
- Rebuild with three tracks leaves the outer container at least `88` px plus the title bar, and the strip's `maximumHeight()` is not `40`.
- Collapsing the overview dock shrinks the outer container to the title bar; expanding restores the track-count height.
