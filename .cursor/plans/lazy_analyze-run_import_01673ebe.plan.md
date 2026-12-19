---
name: Lazy analyze-run import
overview: Defer `main_analyze_run` path resolution, mkdir, and viz backend side effects until first real use (`process_XDFs_main` / `__main__` / attribute access), so Offline Data Manager can import `SpectogramPlottingHelper` without touching Databases/cache roots. Windows `E:/Dropbox...` remains a resolve candidate when paths are needed.
todos:
  - id: lazy-paths
    content: Replace eager path block with _ensure_analyze_run_paths + module __getattr__
    status: completed
  - id: defer-viz
    content: Move mne/hv/pn import side effects into runtime ensure; call from process_XDFs_main and __main__
    status: completed
  - id: smoke-import
    content: Verify class import is side-effect free; path access / process_XDFs_main triggers ensure once
    status: completed
isProject: false
---

# Lazy `main_analyze_run` import setup

## Problem
Importing `SpectogramPlottingHelper` still executes module-level work in [`main_analyze_run.py`](main_analyze_run.py): path resolution, optional `mkdir`, and `mne`/`hv`/`pn` configuration. That is unrelated to the “use computation cache” checkbox and is unnecessary for a class import. Windows still needs the `E:/Dropbox (Personal)/Databases` candidate when analyze-run paths are actually resolved—not at import time.

## Approach
Add a one-shot `_ensure_analyze_run_paths()` (and a small runtime ensure for viz backends) that populates today’s module globals only on first use. Preserve `from main_analyze_run import outputs_root_folder` for helper scripts via PEP 562 module `__getattr__`.

```mermaid
flowchart LR
  importODM["import SpectogramPlottingHelper"] --> classOnly["Class loaded; no path/mkdir/viz setup"]
  callProcess["process_XDFs_main / __main__ / getattr path"] --> ensure["_ensure_analyze_run_paths + viz config"]
  ensure --> resolve["resolve_databases_root incl. Windows E:"]
  resolve --> use["SavedSessionsProcessor / defaults / exports"]
```

## Changes

### 1. Lazy path init in [`main_analyze_run.py`](main_analyze_run.py)
- Replace the eager block (~2051–2076) with:
  - `_PATHS_READY = False`
  - `_ensure_analyze_run_paths()` that sets `db_root_path`, recording/export paths, `pickled_data_path`, `outputs_root_folder`, `lab_recorder_output_path` (same logic as today, including Windows/Mac/`PHO_DB_ROOT` via existing [`resolve_databases_root`](src/phoofflineeeganalysis/offline_data_manager/app_paths.py))
  - Create `pickled_data_path` / outputs fallback dirs only inside this ensure (not on import)
- Add module `__getattr__` for the path names so [`run_monday_friday_within_day_analysis.py`](run_monday_friday_within_day_analysis.py) and [`run_list_preceding_sessions.py`](run_list_preceding_sessions.py) keep working when they import those symbols.
- Call `_ensure_analyze_run_paths()` at the start of `SpectogramPlottingHelper.process_XDFs_main` and at the top of `if __name__ == "__main__":` (before asserts).

### 2. Defer viz / MNE browser side effects
Move these off import into the same ensure path (e.g. `_ensure_analyze_run_runtime()` that calls path ensure then configures once):

```python
mne.viz.set_browser_backend("qt")
mne.set_config("MNE_BROWSER_BACKEND", "qt")
set_log_level("WARNING")
hv.extension('bokeh', logo=False)
hvplot.extension('bokeh')
pn.extension()
```

Trigger from `process_XDFs_main` and `__main__` (same places as path ensure). Class import alone will not configure Qt/Bokeh/Panel.

### 3. Keep Windows behavior when paths are used
No change to [`resolve_databases_root`](src/phoofflineeeganalysis/offline_data_manager/app_paths.py) candidate order beyond what already exists (`PHO_DB_ROOT` → Mac Dropbox → Windows `E:` → Colab). When ensure runs on Windows with `E:/Dropbox...` present, behavior matches the old script defaults. Soft fail / no hard assert remains for library import; hard asserts stay only under `__main__`.

### 4. Smoke check
- `from main_analyze_run import SpectogramPlottingHelper` succeeds without creating AnalysisData dirs solely due to import.
- Accessing `outputs_root_folder` or calling `process_XDFs_main` triggers ensure once.
- Existing AppPaths / `paths.local.yaml` wiring for ODM `cache_root` stays as-is (ODM already passes `cache_root` / `session_catalog` / `included_xdf_paths`).

## Out of scope
- Extracting `SpectogramPlottingHelper` into its own module
- Changing what `use_computation_cache` controls (still only `DiskComputationCache`)
- Broader cleanup of unused `flutter_*` path globals
