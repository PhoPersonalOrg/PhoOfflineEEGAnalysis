---
name: IOGraph speed jerk viz
overview: Compute IOGraph 2D speed (sqrt(dx²+dy²)) and jerk (2nd difference of speed), attach them to detail data, and plot both as time series in a kinematics overlay band above x/y.
todos:
  - id: compute-helper
    content: Add IOGraphProcessor.compute_2d_speed_jerk in iograph_data.py
    status: completed
  - id: renderer-overlay
    content: Enrich detail + plot speed/jerk kinematics band in IOGraphPsychomotorOverlayDetailRenderer
    status: completed
  - id: verify-kinematics
    content: Smoke/unit check speed/jerk values and named plot items
    status: completed
isProject: false
---

# IOGraph 2D speed + jerk visualization

## Definitions

From sorted `t,x,y` (same deltas as existing psychomotor code in [`iograph_data.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\iograph_data.py)):

- `dx, dy = np.diff(x|y, prepend=first)` so index 0 is 0
- **speed** = `sqrt(dx² + dy²)` (per-sample path length; not `/dt`, matching the user’s formula)
- **jerk** = 2nd-order difference of speed: `np.diff(speed, n=2)`, padded with two leading zeros to length `n` (signed)

## Approach

### 1. Shared compute helper (PhoPyMNEHelper)

In [`iograph_data.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\iograph_data.py), add:

```python
@classmethod
def compute_2d_speed_jerk(cls, detail_df: pd.DataFrame) -> pd.DataFrame:
    # returns DataFrame index-aligned with columns ['speed', 'jerk']
```

Empty / `<3` rows → zeros/NaN-safe empties. Do not change `compute_psychomotor_metrics` behavior; it already uses `dist` internally but does not expose it.

### 2. Enrich + plot in IOGraph detail renderer (pyPhoTimeline)

In [`iograph.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\specific\iograph.py) `IOGraphPsychomotorOverlayDetailRenderer`:

- Before render, if `x`/`y` present and `speed`/`jerk` missing, call `compute_2d_speed_jerk` and concat onto a working copy of `detail_data` (covers offline XDF, live, and CSV without mutating shared caches incorrectly).
- Keep base plot as `x`,`y` vs `t`.
- Add a **kinematics band** above the xy range (reuse `_band_geometry` / `_map_to_band` pattern):
  - `speed`: map `[0, vmax]` where `vmax = max(finite speed)` (fallback 1)
  - `jerk`: map `[jmin, jmax]` over finite jerk (fallback `[-1,1]`)
  - Distinct pens (e.g. cyan / magenta), names `speed` / `jerk`
- If psychomotor cols also exist, stack kinematics band first, then psychomotor band above it (extend Y range accordingly in `render_detail` and `get_detail_bounds`).

This matches the existing overlay style and avoids crushing screen-coordinate `x`/`y` with small speed values.

```mermaid
flowchart LR
  xy[x y vs t]
  kinBand[kinematics band speed jerk]
  psychoBand[psychomotor band if cols present]
  xy --> kinBand --> psychoBand
```

### 3. Smoke / unit check

Short test or script assert:

- synthetic linear motion → constant nonzero speed, near-zero jerk after pad
- single spike in speed → nonzero 2nd-diff jerk around the spike
- renderer path with only `t,x,y` produces PlotDataItems named `speed` and `jerk`

## Out of scope

- Changing psychomotor severity math
- Time-normalized velocity (`/dt`)
- Separate dock / track for kinematics only
