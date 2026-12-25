---
name: LAN Session Data Plane
overview: Serve years of offline sessions over LAN as content-addressed, pixel-budgeted tiles from a dedicated always-on data server. Frontends cache those tiles locally; missing products are computed once on the server and kept permanently.
todos:
  - id: index-server
    content: "Stand up pho-session-data index plane: session keys from full xdf_path, manifests, overview intervals, coverage, LAN token"
    status: completed
  - id: tile-1d
    content: Serve existing timeline_bundle.h5 pyramids as immutable LOD tiles; Python client cache; pyPhoTimeline RemotePyramidStore
    status: completed
  - id: spectrogram-tiles
    content: Replace whole-session spectrogram HDF5 reads with chunked time/freq tiles and a viewport fetch path
    status: completed
  - id: compute-ensure
    content: Add ensure/job queue that builds missing visible products once and stores them permanently with PODM provenance
    status: completed
  - id: flutter-remote
    content: Add Flutter remote historical datasources, disk tile cache, and live-ring plus history mixing
    status: completed
  - id: derived-media-search
    content: Pyramid derived 1D tracks, HTTP Range for media, and catalog/feature search for data browsers
    status: completed
isProject: false
---

# LAN offline session data architecture

## Recommendation

The efficient method is a **tile/LOD data plane**, not raw XDF streaming, not LSL replay, and not an extension of [pho-behavioral-mcp](/Users/pho/repo/EmotivEpocRepos2025/ACTIVE_DEV/pho-behavioral-mcp).

Frontends already know how to draw a viewport: pyPhoTimeline [`fetch_viewport_data`](/Users/pho/repo/EmotivEpocRepos2025/ACTIVE_DEV/pyPhoTimeline/pypho_timeline/rendering/datasources/track_datasource.py) reads HDF5 min-max pyramids at a pixel budget; Flutter [`TrackDatasource.fetchViewport`](/Users/pho/repo/EmotivEpocRepos2025/ACTIVE_DEV/flutter_application_final_emotiv_logger/packages/timeline_tracks/lib/src/core/track_datasource.dart) is the same contract. The server should expose that contract over LAN as **immutable, quantized tiles**. Clients cache tiles by content hash and never re-request a hit.

pho-behavioral-mcp stays the **agent plane** (text, PNG, DuckDB, job enqueue). It is bound to localhost, returns MCP text/images, and has no binary array protocol. Timeline scrolling needs a sibling always-on process.

```mermaid
flowchart TB
  subgraph clients [Frontends]
    PyQt[pyPhoTimeline]
    Flutter[flutter_lsl_timeline]
    PODM[PODM calendar]
    Browser[data browsers]
  end

  subgraph server [Always-on data server]
    Index[Index plane JSON]
    Tiles[Tile plane binary]
    Compute[Compute plane jobs]
  end

  subgraph stores [Permanent stores]
    Catalogs[PODM SQLite catalogs]
    Bundles[timeline_bundle.h5 pyramids]
    Spec[spectrogram tile store]
    Derived[derived product store]
    Media[video and media files]
  end

  clients --> Index
  clients --> Tiles
  Index --> Catalogs
  Tiles --> Bundles
  Tiles --> Spec
  Tiles --> Derived
  Tiles --> Media
  Compute --> stores
  MCP[pho-behavioral-mcp] --> Index
  MCP --> Compute
```

## Why this is the performant choice

Current offline viewing already proved the local half of this design:

- [`timeline_bundle.h5`](/Users/pho/repo/EmotivEpocRepos2025/ACTIVE_DEV/pyPhoTimeline/pypho_timeline/feature_store/session_bundle_hdf5.py) stores L0 float32 plus min-max pyramids at strides 8 / 64 / 512 / 4096. Viewport fetch stays off the full DataFrame.
- Overview is cheap: one interval row per session segment.
- Default offline launch loads a recent subset, not the whole catalog.

The parts that will not survive years of LAN scrolling:

- Clients today assume **local files**. PODM talks to the timeline with same-machine `QLocalServer` [`pypho_timeline_offline`](/Users/pho/repo/EmotivEpocRepos2025/ACTIVE_DEV/pyPhoTimeline/pypho_timeline/offline_command_server.py).
- Spectrogram HDF5 is a **whole-session blob**. [`read_session_spectrogram_hdf5`](/Users/pho/repo/EmotivEpocRepos2025/ACTIVE_DEV/pyPhoTimeline/pypho_timeline/feature_store/spectrogram_hdf5.py) loads all of `Sxx`; the renderer keeps full session dicts in RAM.
- [`make_session_id`](/Users/pho/repo/EmotivEpocRepos2025/ACTIVE_DEV/pyPhoTimeline/pypho_timeline/feature_store/catalog.py) keys by XDF **stem**. Flutter `recording.xdf` files collide; the catalog already keys by full `xdf_path`.
- There is no windowed XDF reader. Every cold path is a full `pyxdf` load.
- Flutter live rings are 300 s in RAM with no disk cache and no historical backing.

Rejected alternatives:

- **Ship XDF / pickle / NPZ over HTTP**: clients re-parse and re-compute; payloads are session-sized.
- **NFS/SMB mount of HDF5**: fine for one desktop on the LAN, unusable on iOS/Android, and HDF5 locking over SMB is fragile.
- **LSL replay outlets**: extra decode, no LOD, no search, no derived products.
- **MCP tools returning arrays**: wrong transport, wrong client, token-oriented.

## Process split

Run three long-lived roles on the machine that already holds `PICKLED_COLLECTION`, XDFs, and media:

- **pho-session-data** (new sibling repo): LAN HTTP server. Read-only toward PODM catalogs, same rule as MCP (`mode=ro`, never construct `SessionCatalog`). Owns the tile index, compute queue for viewport-driven products, and its own state dir.
- **PODM / `run_batch_pipeline.py`**: still the writer of session catalog, feature store, and DAG cache. The data server may spawn it as a subprocess, the same way MCP does.
- **pho-behavioral-mcp**: unchanged agent server. Later it can call the data server for arrays instead of opening NPZs itself.

Do not put the tile server inside the MCP process or the Qt apps. MCP must stay lightweight; PODM’s environment is large; Flutter and remote desktops need a stable LAN endpoint.

Bind `0.0.0.0` on a dedicated port (for example 8770). Shared LAN token. Keep MCP on `127.0.0.1:8765`.

## Identity and time

Every product is addressed by:

- `session_key`: resolved `xdf_path` plus `(xdf_size, xdf_mtime_ns)`, matching bundle invalidation. Never the bare filename.
- `product_id`: `eeg`, `motion`, `eeg_quality`, `spectrogram`, `logs`, `jaw_clench`, `cognitive_spectral`, `eeg_manifold`, behavior day, video, …
- `params_digest` / `cache_key_hex`: reuse PODM [`session_computations`](/Users/pho/repo/EmotivEpocRepos2025/ACTIVE_DEV/PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/offline_data_manager/session_catalog.py) provenance so a recipe change invalidates only that node.
- `lod` and `tile_ijk`: quantized grid, not arbitrary `[t0, t1]`.
- Time on the wire: **unix seconds**, same conversion as `phopylslhelper.lsl_stream_timestamps_to_unix_seconds`. Display stays local 12-hour with a/p suffix.

Tile id = hash of those fields plus schema version. HTTP `ETag` is that hash. `Cache-Control: immutable`.

## Three planes

### Index plane (JSON, small)

Used by calendars, search, and timeline overview. Never returns waveforms.

- `GET /v1/sessions?t0=&t1=&q=&status=` paginated session rows from the catalog, with true unix spans.
- `GET /v1/sessions/{session_key}/manifest` streams, channels, fs, available products, coverage (`present` / `stale` / `missing`), interval overview.
- `GET /v1/overview?t0=&t1=&tracks=` merged interval rectangles for the visible window. This is what a multi-year scrubber draws.
- `GET /v1/search` catalog + `session_summary_v1` scalars + transcript/event hits. DuckDB sandbox can mirror MCP’s `eeg_offline_query`.
- `GET /v1/coverage` which visible tracks still need compute.

A years-long overview is catalog intervals plus optional day-density strips, not opened bundles.

### Tile plane (binary, hot path)

`GET /v1/tiles/{tile_id}` returns a packed payload: small header (dtype, shape, t0, dt or t array, channel names, lod) plus contiguous arrays. Prefer **Arrow IPC** or a 64-byte header + raw little-endian buffers. No JSON sample lists. Optional zstd on the HTTP body; arrays themselves stay uncompressed so clients can mmap/view.

Viewport request from a client:

1. Snap `[t0, t1]` and pixel width to the tile grid for the chosen LOD.
2. Look up local disk cache.
3. Fetch only misses, in parallel, coalesced per track.
4. Prefetch one screen of halo in the pan direction.

LOD selection matches today’s pyramid rule: coarsest level whose row count fits `~2 * pixel_width`. Zoomed-in L0 tiles are short in time; zoomed-out tiles are long and cheap.

Product-specific tiles:

- **Continuous 1D** (EEG, motion, eQuality, manifold PCs, mental states, HR, band traces): reuse existing bundle pyramids. Serve min-max pairs at the chosen stride. Keep L0 for sample-accurate zoom.
- **Spectrogram / TFR**: new **chunked** store. Do not keep serving whole `Sxx`. Write `(channel_group, freq, time)` chunks, plus a time/freq pyramid (max-pool or mean-pool in dB). A viewport tile is a 2D image the painter can upload directly. Channel groups stay Frontal / Posterior as today.
- **eQuality overview**: existing 2048-column baked scrims are already a tile; serve those for wide views.
- **Events / logs / interaction / behavior**: time-windowed rows, not pyramids. Index by `t_unix`.
- **Video / screen / webcam**: HTTP Range on the media file, plus a thumbnail strip tile per interval. Do not transcode on pan.
- **Session scalars**: index plane only.

Same-machine pyPhoTimeline may keep reading local HDF5 through the current pyramid handles. Remote clients use HTTP. Both sit behind one datasource interface so renderers do not fork.

### Compute plane (async, permanent)

Visible tracks drive work. A client never blocks the UI on STFT or a DAG node.

- `POST /v1/ensure` with `{session_keys or t0/t1, product_ids, params}`.
- If the product exists, return tile ids immediately.
- If missing, return `202` plus a job id, and optionally a coarser already-present product (for example EEG pyramid while spectrogram builds).
- Progress via SSE `/v1/jobs/{id}/events`. When tiles land, clients fetch them.

Workers:

- Fast path: build/refresh `timeline_bundle.h5` and spectrogram tiles (pyPhoTimeline bundle builder).
- Heavy path: subprocess `run_batch_pipeline.py` / `process_XDFs_main` for DAG goals, writing PODM provenance as today.
- Derived 1D series get the same min-max pyramid treatment as EEG so they scroll at the same cost.

Results are **permanent** on the server, keyed by session fingerprint + node + params. A later session, another frontend, or MCP reuses them. Client caches are a performance layer, not the system of record.

Priority: tiles for the current viewport first, then prefetch halo, then background warm of recently viewed days. Do not compute the entire catalog because someone opened a year view.

## Client architecture

Shared client library per language (Python for pyPhoTimeline/PODM, Dart for Flutter):

- Index client, tile client, disk cache, prefetch, job watcher.
- Cache layout: SQLite index of tile ids + files on disk. Evict by LRU under a byte budget. Immutable hashes mean a hit never needs revalidation except schema/product invalidation lists from the server.
- In-memory: only the current viewport plus halo, already decoded to the renderer’s arrays.

**pyPhoTimeline**: add `RemotePyramidStore` with the same `fetch_dataframe(t0, t1, target_points)` API as [`MultiSessionPyramidStore`](/Users/pho/repo/EmotivEpocRepos2025/ACTIVE_DEV/pyPhoTimeline/pypho_timeline/feature_store/session_bundle_hdf5.py). Keep `prefer_viewport_detail`. Change spectrogram tracks from “load whole session dict” to “fetch viewport tiles”. PODM handoff can keep `QLocalServer` locally, and send session keys + time bounds; the timeline then pulls tiles instead of opening XDFs.

**flutter_lsl_timeline**: keep live LSL rings. Add historical `Remote*TrackDatasource`s that implement `fetchViewport`. Mirror pyPhoTimeline’s `_LiveHistoricalBackingMixin`: history before the ring, live after. Persist tiles with a disk cache; do not grow `bufferSeconds` to hold offline history. Pass pixel width into `fetchViewport` so LOD matches the pane.

**PODM / data browsers**: use the index plane for calendar, search, and coverage. Open a timeline by session key + span, not by copying files to the client.

## Storage layout on the server

Keep existing roots; add only what tiling needs.

- PODM `sessions.sqlite`, `session_features.sqlite`, media catalog: source of truth for identity and provenance.
- pyPhoTimeline feature store: `timeline_bundle.h5` remains the 1D serving format. Fix `session_id` to include a path hash so `recording.xdf` cannot collide.
- New spectrogram tile files beside each session (chunked HDF5 or Zarr). Migrate by reading current `spectrogram.h5` / NPZ once.
- Derived products: pyramid HDF5 (or Arrow files) per `(session_key, product_id, cache_key_hex)`.
- Data-server state: tile index SQLite, job queue, logs. Not a second copy of PODM.

Warm path: after batch compute, build bundles and spectrogram tiles (`--warm-timeline` already exists; extend it). Cold path: first viewport `ensure` builds only the sessions and products on screen.

## Performance budgets

Design for interactive pan on Wi-Fi and wired LAN:

- Overview of a year: one index query, kilobytes to a few megabytes of intervals, no waveforms.
- One EEG pane, 1920 px, 14 ch, min-max: on the order of 1920 * 2 * 14 * 4 bytes ≈ 200 KB uncompressed before HTTP compression. That is the steady-state pan payload.
- Spectrogram pane: one viewport image tile per channel group, not `C × F × T` for the whole session.
- Server: mmap/HDF5 hyperslab, sendfile, thread pool for tile reads, separate process pool for compute. Keep h5py handles in an LRU so pan does not reopen files.
- Client: decode off the UI isolate/thread; paint from the last good tiles while the next LOD loads.

## Phased build

This request is the architecture. Implementation should land in this order so each step is usable:

1. **Identity + index server**: session list, manifests, overview intervals, coverage. PODM and a thin timeline overview can run remotely with no tiles yet.
2. **1D tile serve + Python client cache**: wrap existing bundle pyramids; pyPhoTimeline remote datasource; local disk cache.
3. **Spectrogram tiles**: chunked writer, pyramid, viewport fetch; stop loading full `Sxx` in the offline renderer.
4. **Compute-on-visible**: `ensure` + job events; warm bundles/tiles after batch compute.
5. **Flutter historical datasources** + disk cache + live/history mix.
6. **Derived tracks, media Range, search**, then MCP read-through for arrays.

## Out of scope for the first implementation wave

- Replacing live LSL.
- Changing DAG math in PhoPyMNEHelper.
- Making pho-behavioral-mcp the binary server.
- WAN/cloud sync; LAN token auth is enough at first.
