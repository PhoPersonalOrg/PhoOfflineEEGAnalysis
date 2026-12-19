---
name: Fix IOGraph Y and table
overview: Normalize IOGraph detail into unit Y (like MOTION) so pixel-scale setYRange stops crushing the track layout, and persist speed/jerk onto detailed_df so the Show-table dock includes those columns.
todos:
  - id: unit-y-render
    content: Normalize IOGraph x/y to unit space; map overlays above 1.0; setYRange(0, band_top) only
    status: completed
  - id: persist-kinematics
    content: Add ensure_kinematics_on_detail_df and wire XDF/CSV/live detailed_df so table shows speed/jerk
    status: completed
  - id: verify-y-table
    content: Smoke-check unit Y range + detailed_df columns include speed/jerk
    status: completed
isProject: false
---

# Fix IOGraph Y-axis + table columns

## Problems

1. **Y-axis** — [`IOGraphPsychomotorOverlayDetailRenderer`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\specific\iograph.py) plots raw screen `x`/`y` (`normalize=False`) and calls `plot_item.setYRange(y_min, band_top)` with pixel-scale bounds (~0–2000+). Other tracks are initialized to `[0, 1]` and MOTION/EEG keep unit/normalized lanes. Pixel-scale IOGraph Y fights that convention; EEG looking flat at the bottom with raw hover values is consistent with a ViewBox whose Y span is huge while curves live in `[0,1]`. Tracks are X-linked only (no `setYLink`), so the durable fix is to keep IOGraph in unit Y like everyone else and stop forcing pixel ranges.

2. **Table** — Show-table binds to `datasource.detailed_df` ([`simple_timeline_widget.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\simple_timeline_widget.py) ~1811–1832). `speed`/`jerk` are only computed on a render-time copy in `_ensure_kinematics_cols`, never written to `detailed_df`, so the table stays `t,x,y`.

## Approach

### 1. Unit-space IOGraph rendering

In [`iograph.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\specific\iograph.py):

- Base renderer: `DataframePlotDetailRenderer(channel_names=["x","y"], normalize=True)` (shared min/max or per-channel — match MOTION-style readable lanes in ~`[0,1]`).
- Rebuild kinematics/psychomotor bands relative to unit space: base `y_min=0`, `y_max=1`, then kinematics band ~`1.05–1.35`, psychomotor above that (same fractions as today).
- Replace `setYRange(y_min, band_top)` with `setYRange(0, band_top)` where `band_top` is the unit-space overlay top (≈`1.0` if no overlays).
- Align `get_detail_bounds` to the same unit Y.

### 2. Persist `speed`/`jerk` on `detailed_df`

In [`iograph_data.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\iograph_data.py):

- Add `ensure_kinematics_on_detail_df(detail_df) -> pd.DataFrame` wrapping `compute_2d_speed_jerk` (assign columns if `x`/`y` present; no-op if already present).

Wire it so the table always sees columns:

- Offline XDF: after IOGraph `from_multiple_sources` in [`stream_to_datasources.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\stream_to_datasources.py), set `datasource.detailed_df = ensure_kinematics_on_detail_df(...)`.
- CSV / processor path: call from `master_df_to_detail_df` (or `on_setup` / `from_master_df`) so all master→detail paths get columns.
- Live: after ring-buffer rebuild on `LiveIOGraphTrackDatasource` / `_ensure_detailed_df_locked` for IOGraph.

Keep renderer `_ensure_kinematics_cols` as a safety net (already short-circuits when columns exist).

### 3. Verify

- Synthetic detail: after ensure, `detailed_df` columns include `speed`,`jerk`.
- Renderer with normalize: curves in `[0,1]` band; kinematics above; `viewRange()[1]` stays near unit scale (not ~2000).
- Reload offline session: IOGraph Show-table shows `speed`/`jerk`; EEG/MOTION Y remains usable (`[0,1]` lanes).

## Out of scope

- Separate docks for speed/jerk
- Changing EEG normalization modes
- Introducing Y-linking across tracks
