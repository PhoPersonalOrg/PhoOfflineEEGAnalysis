---
name: FastSwap cache defaults
overview: Update code fallbacks so AnalysisData / computation_cache defaults prefer F:/FastSwap on Apogee, without moving files or changing Dropbox UnparsedData roots.
todos:
  - id: app-paths-resolver
    content: Update app_paths.resolve_default_pickled_data_path to prefer F:/FastSwap AnalysisData before Dropbox
    status: completed
  - id: mcp-mirror
    content: Mirror FastSwap-first pickled fallback in pho-behavioral-mcp podm_paths.py
    status: completed
  - id: timeline-cache
    content: Update pyPhoTimeline DEFAULT_COMPUTATION_CACHE_ROOT (+ offline/live main fallbacks) to prefer FastSwap
    status: completed
  - id: sanity-check
    content: Verify Apogee resolves to FastSwap; Dropbox remains fallback when FastSwap missing
    status: completed
isProject: false
---

# Prefer FastSwap for computation-cache defaults

## Decision

**Code defaults only** — no copy/move of existing Dropbox artifacts. Raw LabRecorder / UnparsedData paths stay on Dropbox. Only AnalysisData / `PICKLED_COLLECTION` / `computation_cache` resolution changes.

## Problem

PODM already uses FastSwap via gitignored [`paths.local.yaml`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\config\offline_data_manager\paths.local.yaml), but bare `main_analyze_run`, pyPhoTimeline, and MCP fallbacks still resolve to `E:/Dropbox (Personal)/Databases/AnalysisData/...`.

## Approach

Keep `resolve_databases_root()` Dropbox-first for **raw** data. Add a separate AnalysisData-aware resolver that prefers FastSwap when present.

```mermaid
flowchart TD
  env["PHO_PICKLED_DATA_PATH / PHO_ANALYSIS_DATA_ROOT"]
  fast["F:/FastSwap/Databases/AnalysisData/..."]
  drop["Dropbox Databases/AnalysisData/..."]
  env --> pick{"first existing"}
  fast --> pick
  drop --> pick
  pick --> pickled["PICKLED_COLLECTION"]
  pickled --> cache["computation_cache"]
```

### 1. PhoOfflineEEGAnalysis — central resolver

In [`app_paths.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\app_paths.py):

- Add `_WINDOWS_ANALYSIS_DB_ROOT = Path(r"F:/FastSwap/Databases")` (or equivalent AnalysisData candidate).
- Change `resolve_default_pickled_data_path()` so candidates are, in order:
  1. `PHO_PICKLED_DATA_PATH` (if set)
  2. `F:/FastSwap/Databases` + `_PICKLED_REL` (if exists)
  3. `resolve_databases_root()` + `_PICKLED_REL` (Dropbox / home / Colab as today)
- Leave `resolve_databases_root()` unchanged (still Dropbox / `PHO_DB_ROOT`).
- Refresh `DEFAULT_PICKLED_DATA_PATH` and the docstring on `resolved_pickled_data_path()` (remove “always Dropbox” wording).

`main_analyze_run`, Batch Lab, session feature store, and ODM fallbacks that call these helpers then land on FastSwap on Apogee without YAML.

### 2. pho-behavioral-mcp — mirror fallback

In [`podm_paths.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pho-behavioral-mcp\src\pho_behavioral_mcp\offline\podm_paths.py): same FastSwap-before-Dropbox candidate order for the pickled fallback when YAML/`PHO_PICKLED_DATA_PATH` are unset. Still read-only; no directory creation.

### 3. pyPhoTimeline — cache constant + mains

- Update [`DEFAULT_COMPUTATION_CACHE_ROOT`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\feature_store\spectrogram_cache_lookup.py) to resolve via existence check: FastSwap `.../PICKLED_COLLECTION/computation_cache` first, else Dropbox (same path shape). Prefer a tiny local helper or env `PHO_PICKLED_DATA_PATH` / `PHO_COMPUTATION_CACHE_ROOT` rather than a hard FastSwap-only constant, so non-Apogee machines keep working.
- Align [`main_offline_timeline.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\main_offline_timeline.py) / [`main_live_timeline.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\main_live_timeline.py) cache fallbacks with that constant. Leave their Dropbox `db_root_path` for **XDF discovery** alone.

### 4. Out of scope

- No physical file migration.
- No notebook / `PendingNotebookCode.py` path rewrites.
- No broad PhoPyMNEHelper dataclass default rewrites (SavedSessionsProcessor etc.) unless a call site clearly feeds the shared computation cache; those remain Dropbox example defaults.
- `paths.local.yaml` already correct — no change required.

### 5. Sanity check

After edits, on Apogee verify:

- `resolve_default_pickled_data_path()` → `F:/FastSwap/Databases/AnalysisData/MNE_preprocessed/PICKLED_COLLECTION`
- `DEFAULT_COMPUTATION_CACHE_ROOT` → `.../computation_cache` under that tree
- With FastSwap absent (or renamed), fallback still returns Dropbox path
