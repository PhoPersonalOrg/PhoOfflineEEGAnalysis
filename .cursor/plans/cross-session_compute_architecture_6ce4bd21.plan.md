---
name: Cross-session compute architecture
overview: "Define a three-layer cross-session computation stack on top of the existing per-session DAG/provenance: a SessionFeatureStore for cheap scalar reuse, a declarative CrossSessionAnalysis registry with co-located visualizations (PNG / interactive HTML / optional Qt), ensure-deps + content-addressed cohort caching, and thin runners that replace the ad-hoc Monday/Friday scripts."
todos:
  - id: cross-session-package
    content: "Add analysis/cross_session package: protocol, registry, CohortRunner, result cache, viz contracts"
    status: completed
  - id: feature-store
    content: Implement SessionFeatureStore + upsert from summary-row path; backfill from existing CSVs
    status: completed
  - id: artifact-accessor
    content: Add lazy/mmap ArtifactAccessor for spectrogram/batch NPZs
    status: completed
  - id: viz-colocated
    content: Define co-located viz API (figures / interactive / optional Qt viewer) + render pipeline on CohortRunner
    status: completed
  - id: migrate-analyses
    content: Register monday_tuesday_pair, weekday_linear_trend, within_day_early_late with compute+viz in one module; slim run_*.py CLIs
    status: completed
  - id: tests
    content: Tests for fingerprint, ensure partitioning, feature-store dedup, viz render from cached tables, one end-to-end fake-cohort run
    status: completed
  - id: batch-lab-hook
    content: "Phase 4: lab.run_cross_session + mount analysis.viewer_class() in Batch Lab after CLI is stable"
    status: completed
isProject: false
---

# Cross-session computational architecture

## Problem (today)

Per-session work is already a versioned DAG with disk cache + catalog provenance:

- Nodes / keys / executor: [`PhoPyMNEHelper/.../protocol.py`](PhoPyMNEHelper/src/phopymnehelper/analysis/computations/protocol.py), [`engine.py`](PhoPyMNEHelper/src/phopymnehelper/analysis/computations/engine.py), [`cache.py`](PhoPyMNEHelper/src/phopymnehelper/analysis/computations/cache.py)
- Recipe + coverage: [`computation_recipe.py`](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/offline_data_manager/computation_recipe.py), `session_computations` in [`session_catalog.py`](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/offline_data_manager/session_catalog.py)
- Batch ensure path: [`batch_lab/context.py`](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/batch_lab/context.py) `ensure_computed`

Cross-session scripts bypass that:

- [`run_monday_tuesday_comparison.py`](PhoOfflineEEGAnalysis/run_monday_tuesday_comparison.py) only reads the newest summary CSV
- [`run_monday_friday_within_day_analysis.py`](PhoOfflineEEGAnalysis/run_monday_friday_within_day_analysis.py) globs/merges all `*session_summaries.csv`, optionally reprocesses missing XDFs in chunks, then loads every spectrogram NPZ for the window

That does not scale (CSV merge drift, full-NPZ residency, no cohort provenance, copy-paste to add a new analysis).

## Chosen approach

Keep the existing **session DAG** as the only place heavy EEG is computed. Add a thin **cohort layer** in PhoOfflineEEGAnalysis that:

1. Selects sessions from `SessionCatalog`
2. Ensures required per-session goals (reuse ODM coverage + `compute_sessions`)
3. Reads **scalars** from a durable feature store (not CSV globs)
4. Streams **heavy arrays** one session at a time
5. Caches the cohort result under a content-addressed key

Authoring surface: **Python subclasses** registered like `ComputationNode` (not YAML-first). **Compute and visualizations are defined on the same class/module.** Thin `run_*.py` stay as CLI entrypoints.

```mermaid
flowchart TD
  author[New CrossSessionAnalysis subclass]
  runner[CohortRunner.ensure_and_run]
  select[SessionSelector via SessionCatalog]
  ensure[Ensure session goals missing or stale]
  features[SessionFeatureStore scalars]
  artifacts[Lazy ArtifactAccessor NPZ mmap]
  cache[CohortResultCache tables by fingerprint]
  viz[Co-located render hooks]
  out[tables PNG HTML Qt]

  author --> runner
  runner --> select
  runner --> ensure
  ensure -->|ODM compute_sessions| sessionDAG[Per-session ComputationNode DAG]
  sessionDAG --> features
  sessionDAG --> artifacts
  runner --> features
  runner --> artifacts
  runner --> cache
  cache --> viz
  author --> viz
  viz --> out
```

## Layer model

### L0 — Session computations (existing)

Unchanged contract: `ComputationNode` + `DiskComputationCache` + `session_computations` + `BatchArtifactStore`.

Cross-session code never reimplements spectrogram/cognitive spectral; it only declares `requires_session_goals`.

### L1 — SessionFeatureStore (new; efficiency core)

Replace “merge every `*session_summaries.csv`” with a SQLite/Parquet store under pickled data, e.g. `{pickled}/computation_cache/session_features.sqlite`.

Schema (conceptual):

- `session_feature_rows(xdf_path, feature_set_id, cache_key_hex, params_digest, computed_at, ...scalar columns or JSON blob...)`
- Primary key: `(xdf_path, feature_set_id, cache_key_hex)`

Population:

- After successful per-session graph / summary row computation in `process_XDFs_main` / `compute_one_session_summary_row`, upsert one row keyed by the same chained cache keys already used for provenance
- Backfill helper: ingest existing summary CSVs once into the store

Read API:

- `SessionFeatureStore.load_frame(xdf_paths | date_window, feature_set_id="session_summary_v1") -> DataFrame`
- Dedup by newest matching key for current recipe (same present/stale logic as `computation_coverage`)

This is what makes Mon/Tue and weekday-trend analyses O(sessions in window) with tiny memory.

### L2 — ArtifactAccessor (new; heavy data)

Thin wrapper over existing NPZ/batch artifacts:

- Resolve path via catalog provenance / `BatchArtifactStore` / spectrogram naming
- `iter_sessions(node_id)` yields one mmap’d payload at a time; caller extracts early/late slices then drops
- No cohort-wide list of loaded `Sxx` arrays

Used by within-day early-vs-late (today’s NPZ loop in `run_within_day_analysis`).

### L3 — CrossSessionAnalysis + CohortRunner (new package)

New package: [`src/phoofflineeeganalysis/analysis/cross_session/`](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/analysis/cross_session/)

Core types:

```python
@dataclass(frozen=True)
class CohortSpec:
    start_local: date | None
    end_local: date | None
    weekdays: tuple[int, ...] | None
    timezone_name: str
    # optional explicit xdf allowlist

@dataclass
class CohortResult:
    """Pure data product of compute() — tables only; no figures."""
    tables: dict[str, pd.DataFrame]
    meta: dict[str, Any] = field(default_factory=dict)

class CrossSessionAnalysis:
    id: str
    version: str
    viz_version: str = "1"  # bump when plot/layout code changes without recomputing tables
    requires_session_goals: tuple[str, ...]
    requires_feature_sets: tuple[str, ...] = ("session_summary_v1",)
    default_params: dict

    def select(self, catalog: SessionCatalog, spec: CohortSpec, params: dict) -> list[Path]: ...
    def compute(self, ctx: CohortContext) -> CohortResult: ...

    # --- co-located visualizations (same class; optional overrides) ---
    def render_figures(self, result: CohortResult, *, out_dir: Path, params: dict) -> list[Path]:
        """Matplotlib Agg summary PNGs under out_dir/plots/. Default: no figures."""
        return []

    def build_interactive(self, result: CohortResult, *, params: dict) -> Any | None:
        """Return a Panel layout (or None). Runner saves embed HTML. Default: None."""
        return None

    def viewer_class(self) -> type | None:
        """Optional Qt QWidget for Batch Lab (subclass CohortResultViewerBase). Default: None."""
        return None
```

`CohortContext` provides:

- `sessions: list[SessionRef]` (path, local_date, weekday, fingerprint/cache keys)
- `metrics: DataFrame` from SessionFeatureStore (filtered to cohort)
- `artifacts: ArtifactAccessor`
- `params`, `output_dir`

`CohortRunner.ensure_and_run(analysis, spec, params, *, export_pngs=True, export_html=True)`:

1. `paths = analysis.select(...)`
2. For each path, compute expected keys for `requires_session_goals` via existing `expected_cache_keys_for_session`
3. Partition into present / missing / stale (catalog coverage)
4. `service.compute_sessions(need, ...)` in chunks (`chunk_size`, `gc.collect()` — keep pattern from monday_friday)
5. Refresh feature-store rows for newly computed sessions
6. Build `data_fingerprint = hash(analysis.id|version|params_digest|sorted(session_cache_keys))`
7. If data-cache hit → load `CohortResult` tables; else `compute(ctx)` and write tables + `manifest.json`
8. Build `viz_fingerprint = hash(data_fingerprint|viz_version|export flags)`
9. If viz-cache miss (or flags request refresh): call `render_figures` / `build_interactive` → write `plots/` + HTML; record paths in viz manifest
10. Return `{result, csv_paths, png_paths, html_path, ...}`

Cohort cache root: `{outputs}/cross_session_cache/{analysis_id}/{data_fingerprint}/` with table Parquet/CSV + `manifest.json`; viz artifacts under `viz/{viz_fingerprint}/`.

**Why split `compute` vs viz:** data cache survives plot-style tweaks; re-running with `--no-pngs` still reuses tables; Batch Lab can mount a live Qt viewer on the same cached `CohortResult` without re-ensuring sessions.

### L4 — Co-located visualization contract

Formalize what [`MondayTuesdayComparison`](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/analysis/weekday_pair_comparison.py) already does ad hoc (`export_paired_line_pngs` + `export_html_report` on the same class), and align Qt with [`batch_lab/viewers`](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/batch_lab/viewers/base.py).

**Three channels, one authoring site:**

| Channel | Method on analysis class | Typical stack | Output |
|---|---|---|---|
| Summary figures | `render_figures(result, out_dir, params)` | Matplotlib `Agg` | `plots/*.png` |
| Interactive report | `build_interactive(result, params)` | Panel + HoloViews (existing Mon/Tue pattern) | single embed `.html` |
| Desktop widget | `viewer_class()` → `CohortResultViewerBase` | PyQt5 (Batch Lab) | in-app panel |

**Shared viz helpers** (not re-copied per analysis) live in `analysis/cross_session/viz/`:

- `savefig_metric_grid(...)`, `paired_line_png(...)`, `focus_metric_filter(...)`
- `panel_dataframe(...)`, `panel_paired_lines(...)`, `save_panel_html(layout, path)`
- `CohortResultViewerBase(QWidget)` with `set_result(CohortResult)` / `refresh()` — parallel to `ResultViewerBase` but keyed by **analysis id**, not session `node_id`

**Authoring rules:**

- Put `compute` + viz methods in the **same module** under `analysis/cross_session/analyses/<id>.py`
- `compute` returns only DataFrames/meta (no `plt` / Panel imports required)
- Viz methods are pure functions of `CohortResult` (+ params); they must not touch XDF/NPZ or trigger ensure
- Optional nested viewer class in the same file:

```python
@register_cross_session
class MondayTuesdayPair(CrossSessionAnalysis):
    id = "monday_tuesday_pair"
    version = "1"
    viz_version = "1"

    def compute(self, ctx) -> CohortResult: ...

    def render_figures(self, result, *, out_dir, params):
        return paired_line_pngs(result.tables["pairs"], result.tables["stats"], out_dir)

    def build_interactive(self, result, *, params):
        return monday_tuesday_panel(result.tables, timezone_name=params["timezone"])

    def viewer_class(self):
        return MondayTuesdayPairViewer  # defined below in same file


class MondayTuesdayPairViewer(CohortResultViewerBase):
    analysis_id = "monday_tuesday_pair"
    display_name = "Monday vs Tuesday"

    def refresh(self) -> None:
        # read self._result.tables; draw pyqtgraph / Qt charts
        ...
```

**CLI flags** (all runners share): `--no-pngs`, `--no-html`, `--refresh-viz` (force viz re-render from cached tables).

**Batch Lab (Phase 4):** `lab.run_cross_session(analysis_id, ...)` returns `CohortResult`; if `viewer_class()` is set, mount that widget in a tab. Session-node viewers (`eeg_manifold`, etc.) stay separate.

## How the two example analyses map

| Today | New analysis id | Inputs | Ensure | Compute | Viz (same module) |
|---|---|---|---|---|---|
| `MondayTuesdayComparison` | `monday_tuesday_pair` | feature store scalars | summary goals | reuse pair/stats helpers from [`weekday_pair_comparison.py`](PhoOfflineEEGAnalysis/src/phoofflineeeganalysis/analysis/weekday_pair_comparison.py) | move `export_paired_line_pngs` → `render_figures`; `export_html_report` → `build_interactive` |
| weekday Mon→Fri trend | `weekday_linear_trend` | feature store + daily aggregate | summary goals | move `run_weekday_trend` body | add focus-metric trend PNGs + optional Panel table/report |
| within-day early/late | `within_day_early_late` | ArtifactAccessor spectrograms | spectrogram (+ cognitive if needed) | stream NPZs; shared `_metrics_from_Sxx_slice` | move early/late + day-course PNG loops into `render_figures` |

`run_monday_tuesday_comparison.py` / `run_monday_friday_within_day_analysis.py` become ~20-line CLIs calling `CohortRunner`.

## Rapid authoring template (target UX)

New analysis = **one module** (compute + viz) + register + optional thin runner:

```python
# analysis/cross_session/analyses/my_new_comparison.py
@register_cross_session
class MyNewComparison(CrossSessionAnalysis):
    id = "my_new_comparison"
    version = "1"
    viz_version = "1"
    requires_session_goals = ("session_summary_scalars",)
    default_params = {"timezone": "America/Los_Angeles", "days": 92, "focus_metrics": FOCUS_METRICS}

    def select(self, catalog, spec, params):
        return catalog.list_sessions_in_local_window(spec.start_local, spec.end_local)

    def compute(self, ctx) -> CohortResult:
        daily = aggregate_daily_metrics(ctx.metrics)
        stats = compute_my_stats(daily, params=ctx.params)
        return CohortResult(tables={"daily": daily, "stats": stats})

    def render_figures(self, result, *, out_dir, params):
        paths = []
        for metric in params.get("focus_metrics", []):
            paths.append(savefig_metric_trend(result.tables["daily"], metric, out_dir / "plots"))
        ## END for metric in params.get("focus_metrics", [])...
        return paths

    def build_interactive(self, result, *, params):
        return pn.Column(
            pn.pane.Markdown(f"# {self.id}"),
            panel_dataframe(result.tables["stats"]),
            panel_metric_overlay(result.tables["daily"], params.get("focus_metrics", [])),
        )

    def viewer_class(self):
        return MyNewComparisonViewer  # optional; omit if CLI/HTML is enough


class MyNewComparisonViewer(CohortResultViewerBase):
    analysis_id = "my_new_comparison"
    display_name = "My New Comparison"
    def refresh(self) -> None: ...
```

Shared helpers extracted once (not re-copied):

- `aggregate_daily_metrics`, metric column filters (already in `weekday_pair_comparison`)
- band/power metric extractors (from monday_friday script)
- viz helpers in `analysis/cross_session/viz/` (PNG + Panel + Qt base)

## Memory / compute rules (hard)

- Never hold more than one heavy session artifact in memory during cohort compute (unless analysis opts into a small windowed buffer)
- Prefer feature-store scalars for anything that does not need time structure
- Ensure-compute chunks default to 3 sessions / low workers (match current script); parallel only across sessions that already have deps satisfied when reading features
- Data cohort cache invalidates when any session dep key or analysis `version`/params change; viz cache invalidates on `viz_version` or export-flag change without recomputing tables
- Date-window selection always goes through catalog indexes, not filesystem globs
- Viz hooks must not load session raw/NPZ; only `CohortResult` tables/meta

## Implementation outline (phased)

### Phase 1 — Foundations
- Add `analysis/cross_session/` package: `protocol.py` (types incl. `CohortResult`), `registry.py`, `feature_store.py`, `artifact_accessor.py`, `cohort_runner.py`, `result_cache.py`
- Add `analysis/cross_session/viz/`: `figures.py`, `interactive.py`, `qt_base.py` (`CohortResultViewerBase`)
- Wire feature-store upsert from existing summary-row path in [`main_analyze_run.py`](PhoOfflineEEGAnalysis/main_analyze_run.py)
- Add `SessionCatalog` query helper for local-date windows (timezone-aware), used by selectors
- Unit tests: fingerprint stability, present/missing/stale ensure partitioning, feature-store upsert/load dedup, viz re-render from cached tables

### Phase 2 — Migrate the two runners (compute + viz co-located)
- Register `monday_tuesday_pair`, `weekday_linear_trend`, `within_day_early_late` — move PNG/HTML bodies onto `render_figures` / `build_interactive` in the same analysis modules
- Refactor shared metrics into `analysis/cross_session/metrics.py`; shared plot builders into `viz/`
- Slim the two `run_*.py` files to argparse + `CohortRunner` (`--no-pngs` / `--no-html` / `--refresh-viz`)
- Keep output folder layout compatible (`monday_tuesday_comparison/`, `monday_friday_trend/`, `within_day_trend/`)

### Phase 3 — First-class `session_summary_scalars` goal (optional but recommended)
- Either treat feature-store write as a light post-node, or register a tiny session node that depends on spectrogram/cognitive outputs and emits only scalars
- Then recipe coverage can mark “summary ready” the same way as other goals

### Phase 4 — Batch Lab / ODM surface (after CLI is solid)
- `lab.run_cross_session("monday_tuesday_pair", days=92)` on selection or date range
- Mount `analysis.viewer_class()` when present (new cohort-viewer registry alongside session-node viewers)
- Day-detail / Batch Lab button: “Run cohort analysis…” listing registered analyses

## What not to do

- Do not fork a second DAG engine inside OfflineEEGAnalysis; extend selection + ensure + aggregate around PhoPyMNEHelper’s session graph
- Do not keep CSV-glob merge as the source of truth once the feature store exists (CSV remains an export sink)
- Do not load full cohort spectrograms for scalar-only analyses
- Do not put Matplotlib/Panel/Qt imports inside `compute()` — keep rendering in viz methods so headless/CI can skip them
- Do not require a separate `viewers/` package per analysis; co-locate optional Qt viewer in the analysis module

## Success criteria

- Adding a new cross-session analysis is mostly **one registered class** (compute + figures + interactive + optional Qt) + thin CLI
- Re-running the same window with unchanged deps is a cohort-cache hit (seconds, not recompute)
- Changing only plot styling (`viz_version` bump) re-renders figures/HTML from cached tables without re-ensuring sessions
- Expanding the window only ensures/computes newly included sessions
- Within-day analysis peak memory stays ~1 spectrogram (+ small tables), independent of day count
