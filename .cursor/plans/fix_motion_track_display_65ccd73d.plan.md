---
name: Fix motion track display
overview: Fix motion lane labels, default channel checkboxes from non-NaN data, and re-check not restoring curves after the recent EPOC X / legacy Gyro naming changes.
todos:
  - id: finite-helpers
    content: Add finite-data channel helpers + default_channel_visibility on MotionTrackDatasource; set channel_names from DF/pyramid when missing
    status: completed
  - id: init-visibility
    content: Initialize TrackRenderer.channel_visibility from finite data (not all-True)
    status: completed
  - id: align-labels
    content: Make lane labels use the same found/visible channel list as curves; force_recreate on set changes
    status: completed
  - id: recheck-paint
    content: Sync visibility in _update_live_normalized_curves + _trigger_visibility_render; fix live refresh timer coalescing
    status: completed
  - id: tests
    content: Add/extend tests for default NaN-based checks, label alignment, and uncheck/recheck restore
    status: completed
isProject: false
---

# Fix motion track naming / visibility display

## Root causes

Three coupled bugs in **pyPhoTimeline** (not PhoOfflineEEGAnalysis):

1. **Misaligned labels vs curves** — Curves use columns present in the viewport DataFrame (`found_channel_names`), but lane labels use `visible_channel_names` = every checked entry in `renderer.channel_names`. Multi-session pyramid / concat unions official `Q/Acc/Mag` with legacy `Acc/Gyro`, so Mag/Q often appear as labels (or empty NaN lanes) beside Acc/Gyro data. See [`motion.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\specific\motion.py) `render_detail` vs [`normalization.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\helpers\normalization.py) `add_channel_renderables_if_needed`.

2. **Default checkboxes ignore data** — [`TrackRenderer.__init__`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\graphics\track_renderer.py) sets every channel `True`. Pyramid [`MultiSessionPyramidStore`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\feature_store\session_bundle_hdf5.py) unions channel names across sessions and `fetch_dataframe` fills missing cols with NaN — so Options shows Acc+Gyro+Q+Mag all checked even when only Acc/Gyro have values (matches your screenshot).

3. **Re-check fails to restore** — Visibility updates live on [`TrackRenderer`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\graphics\track_renderer.py), but `_update_live_normalized_curves` filters with **detail** `renderer.channel_visibility` and can run without a fresh sync; `_trigger_visibility_render` does not copy visibility onto the detail renderer before scheduling refresh; `add_channel_renderables_if_needed` can early-return on a stale name signature.

The terminal `SIGNAL vs Accelerometer` WARN is expected for mixed Cortex/Flutter XDFs and is **not** the display bug (both types already classify as motion).

```mermaid
flowchart LR
  unionNames[Union channel_names Mag Q Acc Gyro]
  visInit[visibility all True]
  labels[Lane labels: visible_channel_names]
  curves[Curves: DF columns intersect names]
  unionNames --> visInit --> labels
  unionNames --> curves
  labels -.->|misaligned| curves
```

## Approach

### 1. Finite-data channel helpers (motion)

Add a small helper (on `MotionTrackDatasource` or next to it in [`motion.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\specific\motion.py)):

- From a DataFrame: channels with `np.isfinite(...).any()` (exclude `t` / `is_valid`).
- From pyramid: channels that have finite `valid_min`/`valid_max` in any handle's `stats_dict` (do **not** treat the `(0.0, 1.0)` bound fallback as proof of data).

On `MotionTrackDatasource.__init__` / `from_multiple_sources` / `get_detail_renderer`:

- If `channel_names` is unset, set it from `motion_df` columns (or pyramid union).
- Expose `default_channel_visibility` = `{ch: ch in finite_set for ch in channel_names}`.

### 2. Initialize TrackRenderer visibility from finite data

In [`track_renderer.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\graphics\track_renderer.py) `__init__`:

- Prefer `datasource.default_channel_visibility` (or compute via helper) instead of all-`True`.
- Keep Options listing the full `channel_names` schema; only the **checked** defaults change.

Also tighten `_merge_live_channel_visibility`: newly discovered live channels default to `True` only if they already have finite samples (or keep True for live-only growth, but do not re-enable previously user-unchecked channels).

### 3. Align labels with plotted channels

- Teach `add_channel_renderables_if_needed` to accept an optional explicit channel list (the same `found_channel_names` after visibility filter), or filter `visible_channel_names` to columns that will be drawn.
- Call sites in `MotionPlotDetailRenderer.render_detail` and `_update_live_normalized_curves` must pass that shared list so Mag/Q never label Acc/Gyro lanes.
- When that list changes (including visibility toggles), pass `force_recreate=True`.

### 4. Fix re-check paint path

In [`track_renderer.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\graphics\track_renderer.py):

- At the start of `_update_live_normalized_curves`, sync `renderer.channel_visibility = self.channel_visibility.copy()` (mirror `_apply_live_viewport_detail`).
- In `_trigger_visibility_render`, sync detail-renderer visibility **before** scheduling refresh / `update_viewport`.
- After visibility changes, force lane recreate (`force_recreate=True` when channel set changes).
- Make `_schedule_live_detail_refresh` restart the timer (or set a dirty flag) so a second toggle while the 100ms timer is active is not dropped.

### 5. Tests

Extend / add in pyPhoTimeline:

- Default visibility: DF with Acc/Gyro finite + Mag all-NaN → Acc/Gyro checked, Mag unchecked.
- Labels: `add_channel_renderables` / render path uses Acc/Gyro names only when Mag is unchecked or absent.
- Toggle: hide AccY then show again → AccY returns in `found_channel_names` / live curve map (close the gap noted in existing hide-only coverage).

## Out of scope

- Changing the SIGNAL/Accelerometer merge WARN (informational).
- Renaming constants in PhoPyMNEHelper (`MOTION_CHANNELS_EPOCX` / `LEGACY_GYRO`) — naming is fine; consumers must stop treating the union template as always-visible.