---
name: Computation provenance tracking
overview: Replace binary session “computed” tracking with per-node provenance (node_id + params + cache key), derive completeness from a required recipe (EEG_COMPUTATION_IDS_ORDERED defaults + YAML/UI overlay), and make Compute fill only missing/stale stages.
todos:
  - id: recipe-config
    content: Add computation_recipe to process_defaults + computation_recipe.py (effective goals/params)
    status: completed
  - id: catalog-provenance
    content: Add session_computations table, record/list/coverage APIs, partial status derivation
    status: completed
  - id: wire-compute
    content: Pass recipe into process_XDFs_main; record per-node provenance; run only missing/stale goals
    status: completed
  - id: options-ui
    content: "Computation Options: always-on defaults + toggleable extra registered goals"
    status: completed
  - id: status-ui
    content: Day detail coverage chips + calendar Partial legend/colors
    status: completed
  - id: tests
    content: Catalog/service/UI tests for coverage, stale-after-new-goal, and provenance write path
    status: completed
isProject: false
---

# Per-computation provenance and required recipe

## Problem

Today the Offline Data Manager treats a session as done via a single catalog `status` (`computed`/`exported`) and one overwritten `params_json`. Real work is already a **DAG of named nodes** with content-addressed disk cache (`node_manifest.csv`), but the catalog/UI never records per-node success or compares against a required set. Adding a new computation therefore cannot mark previously “fully-computed” sessions as incomplete.

## Chosen approach (your option 3)

- **Default required goals** = `EEG_COMPUTATION_IDS_ORDERED` from [PhoPyMNEHelper `eeg_registry.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\analysis\computations\eeg_registry.py).
- **Overlay recipe** in Offline Data Manager `process_defaults` (YAML + Computation Options): enable extra registered nodes and set global / per-node params.
- **Source of truth for “what ran”** = new SQLite child table on the session catalog (synced from compute completion; backfillable from `node_manifest.csv`).
- **Derived session status** from recipe vs provenance (keep export lifecycle separate).

```mermaid
flowchart TD
  recipe[RequiredRecipe defaults plus YAML overlay]
  catalog[sessions row]
  comps[session_computations rows]
  cache[DiskComputationCache node_manifest]
  ui[Calendar and DayDetail badges]
  compute[Compute runs missing or stale goals only]

  recipe --> ui
  comps --> ui
  catalog --> ui
  compute -->|on success| comps
  compute -->|writes blobs| cache
  comps -->|derive status| catalog
  recipe --> compute
```

## Data model

### 1. Recipe (config)

Extend [`process_defaults`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\config\offline_data_manager\paths.yaml) / [`DEFAULT_PROCESS_DEFAULTS`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\app_paths.py):

```yaml
process_defaults:
  # existing keys...
  computation_recipe:
    extra_goals: []                    # e.g. [frontal_midline_theta]
    global_params:
      mask_bad_annotated_times: false
    params_by_node: {}                 # optional per-node overrides
```

Effective goals = unique(`EEG_COMPUTATION_IDS_ORDERED` + `extra_goals`), validated against the registered registry. Helper module e.g. `offline_data_manager/computation_recipe.py`: `effective_goals()`, `effective_params()`, `expected_node_fingerprint(node_id)`.

### 2. Provenance table (catalog)

Add to [`session_catalog.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\session_catalog.py):

```sql
CREATE TABLE IF NOT EXISTS session_computations (
  xdf_path TEXT NOT NULL,
  node_id TEXT NOT NULL,
  cache_key_hex TEXT NOT NULL,
  params_json TEXT,
  params_digest TEXT,
  node_version TEXT,
  protocol_version TEXT,
  dep_keys_json TEXT,
  computed_at TEXT NOT NULL,
  PRIMARY KEY (xdf_path, node_id, cache_key_hex)
);
CREATE INDEX IF NOT EXISTS idx_session_comps_path ON session_computations(xdf_path);
CREATE INDEX IF NOT EXISTS idx_session_comps_node ON session_computations(xdf_path, node_id);
```

APIs:
- `record_computation(...)` / `record_computations_batch(...)`
- `list_computations(xdf_path) -> DataFrame`
- `computation_coverage(xdf_path, recipe) -> {present, missing, stale}` where **present** = row whose `cache_key_hex` matches the key expected for current recipe+session fingerprint; **stale** = node exists but only with different keys/params; **missing** = no rows for that node.
- Optional `backfill_from_node_manifest(cache_root)` for existing caches.

Keep `sessions.status` as the **derived summary** used by calendar paint (add `partial` to `SESSION_STATUSES` + colors/legend). Export remains orthogonal: `exported` when FIF/MAT exists **and** recipe is complete; otherwise prefer `partial` / `computing` / `failed` / `discovered`.

Derivation rules:
- no provenance and never run → `discovered`
- in flight → `computing`
- some required nodes present, gaps remain → `partial`
- all required nodes present with matching keys → `computed` (or `exported` if FIF/MAT)
- last run failed with no usable coverage → `failed`

### 3. Write path on Compute

In [`main_analyze_run.py` `process_XDFs_main`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\main_analyze_run.py):
- Accept recipe goals/params (from service `process_defaults`).
- After `run_eeg_computations_graph` (prefer the non-legacy API so extra goals are returned), record **each completed goal node** into `session_computations` using the executor’s `dep_keys` / cache meta (extend GraphExecutor lightly to return per-node keys, or recompute keys the same way `DiskComputationCache.resolve_key_for_node` does after run).
- Recompute derived `sessions.status` via coverage.
- Stop treating FIF-only `mark_exported` as wiping computation provenance; export columns stay on `sessions`, computation rows accumulate.

In [`service.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\service.py):
- `compute_sessions` / `process_sessions` pass effective recipe.
- Before running, compute **missing+stale goals** per session and pass those as `goals` so cache hits still satisfy deps but work focuses on gaps (full graph expansion via existing `expand_required_nodes`).
- Still warm timeline bundles after EEG graph when configured; treat timeline warm as a **separate optional recipe stage** later if needed (v1: EEG DAG nodes + FIF export flag only).

## UI

### Computation Options ([`computation_options_dialog.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\ui\dialogs\computation_options_dialog.py))
- Checklist of registered nodes: defaults from `EEG_COMPUTATION_IDS_ORDERED` shown checked+disabled (always required); extras toggleable → `extra_goals`.
- Keep existing FIF/cache/mtime/workers controls; surface `global_params.mask_bad_annotated_times` (and leave `params_by_node` editable later if needed — v1: global params + extra goal toggles).

### Day detail ([`day_detail.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\ui\widgets\day_detail.py))
- Status badge uses derived status (`partial` included).
- Chips: short coverage like `4/7` or per missing node ids (tooltip lists missing/stale with param digest).
- Compute button tooltip: “Compute N missing stages across M sessions” when selection has gaps.

### Calendar ([`month_calendar.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\ui\widgets\month_calendar.py) + status colors)
- Add **Partial** to legend / `SESSION_STATUS_HEX`.

### Service `day_records`
- Attach `computation_coverage` summary fields so the UI does not re-query blindly.

## Out of scope for v1
- Tracking summary CSV / HTML / NPZ / HDF5 export sinks as recipe stages (Analyze Run path).
- Full per-node parameter editors beyond global params + enable extras.
- Fixing the known `use_mtime_in_cache_key=False` still including mtime via `session_fingerprint_for_raw_or_path` (note as follow-up; do not block provenance).

## Tests
- Catalog: record + coverage for missing/stale/complete; status derivation with FIF → exported vs computed.
- Service/recipe: effective goals = ordered + extras; invalid extra rejected.
- UI smoke: partial badge/chips; enabling an extra goal flips a previously complete sample session to needing compute (coverage-based).
- Process path unit test with mocked graph returning keys → `session_computations` rows written.

## Implementation order
1. Recipe helper + YAML defaults
2. `session_computations` schema + coverage/status derivation APIs
3. Wire `process_XDFs_main` / service to goals + provenance writes + incremental goals
4. Computation Options extras UI
5. Day detail / calendar partial presentation
6. Tests + sample data updates
