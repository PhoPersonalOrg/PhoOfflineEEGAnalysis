---
name: Private MNE helper sibling
overview: Create a private sibling package PhoPyMNEHelperPrivate (import phopymnehelper_private) that depends on public phopymnehelper, hosts personal routines/classification plus private SpecificComputationBase nodes, and plugs into existing consumers via the same editable uv path pattern.
todos:
  - id: scaffold-private-repo
    content: Scaffold PhoPyMNEHelperPrivate (pyproject, hatchling src, README, private GitHub remote)
    status: pending
  - id: routines-library
    content: Implement routines YAML + model/cascade/resolve/fuzzy/rules in phopymnehelper_private.routines
    status: pending
  - id: private-registry
    content: Add ensure_private_nodes + bootstrap.ensure_loaded for DEFAULT_REGISTRY discovery
    status: pending
  - id: wire-consumers
    content: uv-add private package to Offline + MCP (+ Timeline dep); PODM routine columns; MCP DuckDB enrichment
    status: pending
  - id: tests
    content: "Unit tests: BrinGrass cascade, overnight wrap, fuzzy period_at, weekday bindings"
    status: pending
isProject: false
---

# Private sibling to PhoPyMNEHelper

## Decision

Put all personal/private analysis (named routines, classification rules, private computation nodes) in a **new private GitHub repo** that sits next to public [`PhoPyMNEHelper`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper) and is consumed the same way — required dep + editable path (or private git URL).

| | Public | Private |
|--|--------|---------|
| Repo folder | `PhoPyMNEHelper` | `PhoPyMNEHelperPrivate` |
| Dist name | `phopymnehelper` | `phopymnehelper-private` |
| Import | `phopymnehelper` | `phopymnehelper_private` |
| Depends on | (public stack) | `phopymnehelper` |

Do **not** put routines under PhoOfflineEEGAnalysis `config/` or `src/` — that keeps personal schedule text and binge-style rules out of any public-facing tree and lets pyPhoTimeline / MCP / Offline all share one private library.

## Why this folds in cleanly

Consumers already pin MNE helper as a sibling path dep (not a workspace member):

```toml
# existing in PhoOfflineEEGAnalysis / pyPhoTimeline / pho-behavioral-mcp
dependencies = ["phopymnehelper", ...]
[tool.uv.sources]
phopymnehelper = { path = "../PhoPyMNEHelper", editable = true }
```

Add the twin the same way (and later swap path → private git URL when cloning elsewhere):

```toml
dependencies = ["phopymnehelper", "phopymnehelper-private", ...]
[tool.uv.sources]
phopymnehelper = { path = "../PhoPyMNEHelper", editable = true }
phopymnehelper-private = { path = "../PhoPyMNEHelperPrivate", editable = true }
```

Public PhoPyMNEHelper stays unchanged for v1. Private nodes register into the **same** `DEFAULT_REGISTRY` already used by [`EEGComputationRegistryHelper`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\analysis\computations\eeg_registry.py) / [`SessionComputationRegistry.discover_modules`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\analysis\computations\session_computation.py). Opt-in via existing PODM `extra_goals` — do not add private ids to public `EEG_COMPUTATION_IDS_ORDERED`.

```mermaid
flowchart LR
  subgraph public [Public]
    MNE[phopymnehelper]
  end
  subgraph private [Private GitHub]
    PRIV[phopymnehelper_private]
    YAML[config/routines YAML]
  end
  Offline[PhoOfflineEEGAnalysis PODM]
  Timeline[pyPhoTimeline]
  MCP[pho-behavioral-mcp]
  PRIV --> MNE
  YAML --> PRIV
  Offline --> MNE
  Offline --> PRIV
  Timeline --> MNE
  Timeline --> PRIV
  MCP --> MNE
  MCP --> PRIV
```

## Private repo layout

Create at `ACTIVE_DEV/PhoPyMNEHelperPrivate/` (sibling of PhoPyMNEHelper):

```
PhoPyMNEHelperPrivate/
  pyproject.toml                 # name=phopymnehelper-private; deps=[phopymnehelper]; hatchling src
  README.md                      # private; how to uv-add path vs git
  config/routines/
    routines.yaml                # California + BrinGrass + bindings + rules
  src/phopymnehelper_private/
    __init__.py
    analysis/computations/
      private_registry.py       # ensure_private_nodes() → discover_modules(...)
      specific/                  # SpecificComputationBase subclasses (future private metrics)
    routines/
      model.py                   # Routine, PeriodBlock, Binding, ClassificationRule
      timeparse.py               # 12h a/p parse/format; overnight wrap
      cascade.py                 # extends + period override + subsequent shift
      resolve.py                 # active_routine(date), expand_day, period_at(hard|fuzzy)
      catalog.py                 # load YAML; default path = package config/
      rules.py                   # validate + evaluate period/duration predicates
    bootstrap.py                 # one-shot: ensure_private_nodes() for app startup
  tests/
    test_cascade_bringrass.py
    test_period_fuzzy.py
    test_weekday_binding.py
```

`pyproject.toml` mirrors public helper: `requires-python = ">=3.10,<3.12"`, hatchling, `[tool.uv.sources] phopymnehelper = { path = "../PhoPyMNEHelper", editable = true }`.

GitHub: private repo (same org you use for private work; local `origin` later). Day-to-day branch `develop`, default `master` to match PhoPyMNEHelper.

## Routines / variants (lives in this private package)

Two layers in `config/routines/routines.yaml` (`format: pho.routines.v1`):

1. **Routine templates** — ordered contiguous period blocks; `extends` + named period override with **cascade subsequent** (BrinGrass: dinner `7:30p–8:30p` → evening blocks slide by Δend; preceding block end snaps to new dinner start).
2. **Bindings** — date range + weekday → which template is active.
3. **Classification rules** — e.g. `period=sleep` + signal predicate + `duration_gte_minutes=30` → state `binge` (schema + evaluator; signal backends filled as features exist).

Fuzzy: catalog-level `fuzzy_minutes` (default ~15); `period_at(..., mode="fuzzy")` for classification; hard edges for display/PODM day labels.

Times: 12-hour with a/p (`5a`, `6:30p`), timezone `America/Los_Angeles`.

## Consumer wiring (minimal)

1. **All three apps** — add `phopymnehelper-private` dep + uv source; call `phopymnehelper_private.bootstrap.ensure_loaded()` once at startup (registers private computation nodes; loads routine catalog).
2. **PODM** ([`session_catalog.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\offline_data_manager\session_catalog.py) / calendar) — on catalog refresh, resolve `routine_id` / `routine_name` per `recording_day_date` via `routines.resolve`; persist columns (or a small `routine_days` table). Calendar shows which template applies.
3. **pho-behavioral-mcp** ([`providers/eeg_offline.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pho-behavioral-mcp\src\pho_behavioral_mcp\providers\eeg_offline.py)) — enrich DuckDB `sessions` with `routine_id`, `routine_name`, and period at session start; expose `routines` / `routine_days` tables for `eeg_offline_query`. Keep MCP read-only toward PODM stores; YAML is owned by the private package.
4. **pyPhoTimeline** — dep only for now (so private compute/tracks can import later); no schedule track in v1.

## Explicit non-goals for v1

- No changes to public PhoPyMNEHelper API or `EEG_COMPUTATION_IDS_ORDERED`.
- No PEP 621 entry-point plugin system yet (call `ensure_private_nodes` explicitly; entry points can come later in both packages).
- No shipping personal routines into any public repo.

## Implementation order

1. Scaffold private repo + `uv sync` against sibling PhoPyMNEHelper.
2. Routines YAML + library (cascade, fuzzy, bindings, rules schema).
3. `private_registry` / `bootstrap` hooks.
4. Wire Offline + MCP deps and routine columns/query enrichment.
5. Tests for BrinGrass cascade, overnight sleep, fuzzy edges, weekday binding.