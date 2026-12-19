---
name: Binge IOGraph timeline track
overview: Implement real iograph_mouse_activity bout detection gated to routine sleep windows in PhoPyBehavioralHelper, emit binge epochs (start_t, stop_t, label, comment), and show them on a new pyPhoTimeline interval track.
todos:
  - id: binge-classifier
    content: "PhoPyBehavioralHelper: iograph activity bouts + classify_binge_epochs + SpecificComputationBase + tests"
    status: completed
  - id: binge-track-ds
    content: "pyPhoTimeline: BingeEpochsTrackDatasource + ensure_binge_epochs_track helper"
    status: completed
  - id: binge-track-wire
    content: Add Track menu + timeline_builder day-load hook from IOGraph detailed_df
    status: completed
isProject: false
---

# Binge epochs from IOGraph during sleep

## Goal

Turn the existing YAML rule (`binge_sleep_iograph`: sleep + `iograph_mouse_activity` ≥ 30 min) into concrete **named epochs** and a **new timeline track**.

Epoch schema (as specified):

| column | value |
|--------|--------|
| `start_t` | unix float |
| `stop_t` | unix float |
| `label` | `"binge"` |
| `comment` | `""` |

## Activity definition (new; currently missing)

There is no real `iograph_mouse_activity` signal today — only the rule id. Define it in PhoPyBehavioralHelper as:

1. From IOGraph `detail_df` (`t`, `x`, `y`; ensure `speed` via `IOGraphProcessor.ensure_kinematics_on_detail_df`).
2. Sample **active** when `speed >= speed_eps` (default `1.0` px/sample).
3. Collapse to bouts with gap break `max_gap_s=120`, merge `merge_gap_s=60` (local helpers mirroring [`mask_to_intervals`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\behavior_video\intervals.py) — do **not** import Offline; keep private package free of that dep).
4. Intersect bouts with **hard** routine `sleep` windows from `active_routine` / `expand_day` for local dates covering the data span (`America/Los_Angeles`).
5. Keep intersections with duration ≥ rule `duration_gte_minutes` (default 30 from catalog rule `binge_sleep_iograph`).
6. Emit epochs with `label="binge"`, `comment=""`.

```mermaid
flowchart LR
  IOGraph[IOGraph detail_df t x y] --> Active[speed threshold bouts]
  Catalog[routines.yaml sleep + rule] --> Sleep[sleep windows]
  Active --> Intersect[intersect + duration filter]
  Sleep --> Intersect
  Intersect --> Epochs["epochs start_t stop_t label comment"]
  Epochs --> Track[BINGE_EPOCHS timeline track]
```

## PhoPyBehavioralHelper (private compute)

Add under [`src/phopybehavioralhelper/`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyBehavioralHelper\src\phopybehavioralhelper):

- `routines/iograph_activity.py` — `mouse_activity_bouts(detail_df, ...) -> DataFrame[start_t, stop_t]`
- `routines/binge.py` — `classify_binge_epochs(detail_df, catalog=None, rule_id="binge_sleep_iograph") -> DataFrame[start_t, stop_t, label, comment]` using `get_catalog()`, sleep expand, rule duration
- `analysis/computations/specific/binge_iograph.py` — `BingeIOGraphComputation(SpecificComputationBase)` with `computation_id="binge_iograph_sleep"`, `compute` accepting detail/IOGraph context and returning the epochs df (auto-registered via existing [`ensure_private_nodes`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyBehavioralHelper\src\phopybehavioralhelper\analysis\computations\private_registry.py))

Export `classify_binge_epochs` from `routines` / bootstrap for timeline use.

Tests in `tests/test_binge_epochs.py`: synthetic sleep-window mouse runs (short vs ≥30 min; activity outside sleep ignored; overnight sleep wrap).

## pyPhoTimeline (display)

Add [`pypho_timeline/rendering/datasources/specific/binge.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\specific\binge.py):

- `BingeEpochsTrackDatasource(IntervalProvidingTrackDatasource)` — map `start_t`/`stop_t` → `t_start`/`t_duration`; single lane; distinct binge color; tooltip shows label + local 12h times.
- `build_binge_track_from_iograph_detail(detail_df) -> datasource`
- `ensure_binge_epochs_track(timeline, builder, detail_df_or_iograph_datasources)` — replace-or-add track named `BINGE_EPOCHS`

Wire:

1. **Add Track menu** in [`MainTimelineWindow.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\TimelineWindow\MainTimelineWindow.py) — gather `detailed_df` from existing `IOGraph*` datasources on the timeline (concat), run classifier, add track. If no IOGraph data, status message.
2. **Day/session load** in [`timeline_builder.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\timeline_builder.py) — after IOGraph tracks are built from XDF (same place behavior/interaction hooks live ~1396+), call `ensure_binge_epochs_track` when any IOGraph `detailed_df` is non-empty.

Call `phopybehavioralhelper.bootstrap.ensure_loaded()` before classify (Timeline already depends on `phopybehavioralhelper`).

## Non-goals for this pass

- No PODM/MCP binge columns yet (epochs are timeline-first).
- No public PhoPyMNEHelper changes.
- Do not use AnnotationStore for these computed epochs.

## Implementation order

1. Bout + binge classifier + unit tests in PhoPyBehavioralHelper.
2. Timeline datasource + ensure helper.
3. Add Track menu + day-load hook.
4. Smoke: load a night with IOGraph → see `BINGE_EPOCHS` rects only for sleep stretches ≥30 min of movement.
