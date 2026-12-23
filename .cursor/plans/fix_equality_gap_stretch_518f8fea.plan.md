---
name: Fix eQuality gap stretch
overview: The eQuality detail heatmap forward-fills the last quality sample across hours with no recording. Stop that fill at session-epoch boundaries so the track matches MOTION/spectrogram epochs, while keeping the existing single ImageItem viewport path.
todos:
  - id: gap-aware-heatmap
    content: Add interval coverage + sample-gap hold limits to quality_df_to_heatmap / forward_fill_quality_to_time_grid
    status: completed
  - id: wire-renderers
    content: Pass datasource intervals into EEGQ viewport heatmap and overlay heatmap call sites
    status: completed
  - id: add-tests
    content: Add multi-session gap tests and run targeted pytest
    status: completed
isProject: false
---

# Fix eQuality heatmap stretching across recording gaps

## Cause

The overview is already correct: [`EEGQ_Epoc X eQuality`](pypho_timeline/rendering/datasources/stream_to_datasources.py) uses the same per-XDF `intervals_df` rows as MOTION and EEG, which is why the screenshot overview shows discrete gray epochs.

The detail lane is wrong. Offline loads prefer session bundles (`prefer_cached_bundles=True`). Bundle hydration sets `prefer_viewport_detail = True` on the eQuality datasource:

```422:437:pypho_timeline/feature_store/session_bundle_builder.py
        elif kind == "eeg_quality":
            ...
            ds.prefer_viewport_detail = True
```

[`TrackRenderer.update_viewport`](pypho_timeline/rendering/graphics/track_renderer.py) then skips per-interval rendering and rebuilds **one** heatmap over the current view:

```1105:1108:pypho_timeline/rendering/graphics/track_renderer.py
            if isinstance(detail_data, pd.DataFrame) and getattr(self.detail_renderer, 'supports_live_incremental_quality_heatmap', False):
                self._clear_live_equality_scatter_items()
                self._update_live_quality_heatmap_image(detail_data)
```

[`_update_live_quality_heatmap_image`](pypho_timeline/rendering/graphics/track_renderer.py) passes the ViewBox `t_start`/`t_end` into [`quality_df_to_heatmap`](pypho_timeline/rendering/helpers/quality_heatmap.py). That helper builds a uniform time grid and **step-holds** the last CQ sample onto every later column:

```132:143:pypho_timeline/rendering/helpers/quality_heatmap.py
    idx = np.searchsorted(t_samples, t_grid, side='right') - 1
    valid = idx >= 0
    ...
        mapped[~valid] = 0
        out[ci, :] = mapped
```

`fetch_viewport_data` returns concatenated samples from every overlapping session, with **no rows in the gap**. Forward-fill therefore paints session A's last quality across hours of empty time until session B. That is the continuous green bar in the screenshot.

Peer tracks already avoid this:
- MOTION breaks polylines at large `dt` via `_compute_inter_session_gap_mask`
- Spectrograms draw one `ImageItem` per session interval
- EEG quality **overlay** reuses per-session baked scrims (`scrim_*` on bundle handles) when zoomed out

The dedicated EEGQ track never uses those baked scrims and never masks gap columns.

```mermaid
flowchart TD
  bundles[Session bundles] --> vpFetch["prefer_viewport_detail fetch"]
  vpFetch --> concat["Concatenated CQ samples, gaps empty"]
  concat --> grid["Viewport time grid"]
  grid --> ffill["Forward-fill last sample"]
  ffill --> bar["One ImageItem spanning gaps"]
```

## Fix

Keep the efficient path: one cached `ImageItem`, `setImage()`, viewport-bounded fetch. Change only how gap columns are filled.

### 1. Gap-aware heatmap conversion

In [`quality_heatmap.py`](pypho_timeline/rendering/helpers/quality_heatmap.py):

- Add optional `coverage_intervals` (`t_start`/`t_end` or `t_duration`) to `quality_df_to_heatmap` and `forward_fill_quality_to_time_grid`.
- After step-hold, set grid columns whose time is outside every coverage interval to tier/index `0` (unknown/black), matching empty regions on MOTION/spectrogram tracks.
- Also stop holding a sample across a large sample-time jump, using the same style of threshold as motion (`max(2.0, 25 * median positive dt)`). This covers callers that omit intervals, and internal dropouts inside a file-span interval.
- Keep intra-session step-hold: quality is sparse relative to the display grid, so holding until the next sample **inside** a session stays correct.
- Vectorize the mask over the existing `<=2048` columns. Do not allocate a grid larger than the viewport.

Existing tests that expect hold-until-next-sample (`test_forward_fill_holds_last_tier_until_next_sample`) stay valid because those samples are contiguous.

### 2. Pass session epochs from the renderers

- [`TrackRenderer._update_live_quality_heatmap_image`](pypho_timeline/rendering/graphics/track_renderer.py): pass `datasource.intervals_df`.
- [`EEGQualityHeatmapDetailRenderer.render_detail`](pypho_timeline/rendering/detail_renderers/generic_plot_renderer.py): already clips to one interval when present; still pass coverage so an `interval is None` viewport fallback cannot smear.
- Same helper kwargs on the EEG overlay heatmap calls in `track_renderer.py` (`_render_quality_overlay_for_cache`, `_update_live_quality_overlay`) so a missing baked-scrim path cannot paint opaque unknown scrim across gaps.

Live LSL eQuality uses one growing stub interval, so live history stays continuous.

Do **not** switch EEGQ back to one `ImageItem` per session. That would be correct but slower with many loaded recordings. Per-session baked scrims can stay an EEG-overlay optimization; EEGQ keeps the incremental viewport image.

### 3. Tests

Extend [`tests/test_quality_heatmap.py`](tests/test_quality_heatmap.py):

- Two sessions (`t=0..2` good, gap, `t=100..102` poor) on a grid covering `0..102`: gap columns are `0`, session columns keep their tiers.
- Coverage intervals alone blank the gap even if sample `dt` is moderate.
- Contiguous intra-session hold still works.

Add a small renderer-level check if cheap: `_update_live_quality_heatmap_image` with two interval rows does not paint the gap.

Run: `uv run pytest tests/test_quality_heatmap.py tests/test_epocx_live_and_historical_display.py tests/test_lsl_datasource.py -q`

## Out of scope

- Changing overview interval construction
- Rebuilding session bundles or baked scrim format
- Spectrogram / MOTION rendering
