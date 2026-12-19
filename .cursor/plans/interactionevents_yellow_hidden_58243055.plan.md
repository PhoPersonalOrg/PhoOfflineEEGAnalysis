---
name: InteractionEvents yellow hidden
overview: Make the InteractionEvents timeline dock yellow and start it collapsed, using the same dock color scheme and startup collapse path already used for Motion and the log.
todos:
  - id: dock-yellow
    content: Map INTERACTION_ (not INTERACTION_RATE_) dock scheme to yellow and darken yellow title text
    status: completed
  - id: interval-yellow
    content: Set InteractionEvents overview interval pen/brush to yellow for XDF and live datasources
    status: completed
  - id: collapse-startup
    content: Collapse INTERACTION_InteractionEvents on live startup, initial XDF build, and later XDF append
    status: completed
isProject: false
---

# InteractionEvents: yellow, collapsed at startup

The raw stream track is named `INTERACTION_InteractionEvents` (live LSL and offline XDF). Its dock title currently falls through to red in [`default_dock_named_color_scheme_key`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\stream_to_datasources.py), and nothing collapses it on startup. Computed day tracks (`INTERACTION_<date>`, `INTERACTION_RATE_<date>`) stay as they are.

## Color

In `default_dock_named_color_scheme_key`, return `yellow` when the name starts with `INTERACTION_` and is not `INTERACTION_RATE_`. That uses the existing `NamedColorScheme.yellow` (`#e6d040`) already applied in [`add_tracks_from_datasources`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\simple_timeline_widget.py).

Set the yellow scheme’s title text to dark (`#1a1a1a`) in [`dock_display_configs.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\docking\dock_display_configs.py). Nothing else uses yellow today, and white text on `#e6d040` is hard to read.

Also set the overview interval pen/brush to yellow after construction, because `IntervalProvidingTrackDatasource` overwrites interval colors to grey:

- Offline branch in [`stream_to_datasources.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\stream_to_datasources.py) after `from_multiple_sources` for the interaction stream.
- [`LiveInteractionEventsTrackDatasource`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\specific\lsl.py) right after `super().__init__`. Live interval rebuilds copy the existing pen/brush, so later updates keep yellow.

## Hidden at startup

Collapse the dock the same way Motion and the log already do (`perform_programmatic_collapse`). The track still loads; the title bar / overflow chip expands it.

- Add `INTERACTION_InteractionEvents` to `LIVE_DEFAULT_COLLAPSED_DOCK_IDENTIFIERS` and to the default list in `default_post_timeline_create_display_updates` in [`timeline_builder.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\timeline_builder.py).
- In `apply_loaded_xdf_bundles_on_ui_thread`, collapse newly added docks named `INTERACTION_InteractionEvents` alongside the existing `MOTION_` collapse. Later XDF refresh/append uses this path and does not re-run the startup list.

## Check

Small assertion that `default_dock_named_color_scheme_key("INTERACTION_InteractionEvents") == "yellow"` and that `INTERACTION_RATE_...` is unchanged. No notebook or GUI launch.
