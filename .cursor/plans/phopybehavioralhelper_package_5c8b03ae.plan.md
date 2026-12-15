---
name: PhoPyBehavioralHelper package
overview: Create a private sibling package PhoPyBehavioralHelper (import phopybehavioralhelper) that depends on public phopymnehelper, hosts personal routines/classification plus private SpecificComputationBase nodes, and plugs into Offline/MCP/Timeline via the same editable uv path pattern.
todos:
  - id: scaffold-private-repo
    content: Scaffold PhoPyBehavioralHelper (pyproject name=phopybehavioralhelper, hatchling src, README, private GitHub)
    status: completed
  - id: routines-library
    content: Implement routines YAML + model/cascade/resolve/fuzzy/rules in phopybehavioralhelper.routines
    status: completed
  - id: private-registry
    content: Add ensure_private_nodes + bootstrap.ensure_loaded for DEFAULT_REGISTRY discovery
    status: completed
  - id: wire-consumers
    content: uv-add phopybehavioralhelper to Offline + MCP (+ Timeline); PODM routine columns; MCP DuckDB enrichment
    status: completed
  - id: tests
    content: "Unit tests: BrinGrass cascade, overnight wrap, fuzzy period_at, weekday bindings"
    status: completed
isProject: false
---

# PhoPyBehavioralHelper (private sibling)

## Decision

Put all personal/private behavioral analysis (named routines, classification rules, private computation nodes) in a **new private GitHub repo** named **PhoPyBehavioralHelper**, sitting next to public [`PhoPyMNEHelper`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper) and consumed the same way — required dep + editable path (or private git URL).

| | Public | Private |
|--|--------|---------|
| Repo folder | `PhoPyMNEHelper` | `PhoPyBehavioralHelper` |
| Dist name | `phopymnehelper` | `phopybehavioralhelper` |
| Import | `phopymnehelper` | `phopybehavioralhelper` |
| Depends on | (public stack) | `phopymnehelper` |

Do **not** put routines under PhoOfflineEEGAnalysis `config/` or `src/` — keeps personal schedule/state text out of public trees and lets pyPhoTimeline / MCP / Offline share one private library.

## Why this folds in cleanly

Consumers already pin MNE helper as a sibling path dep:

```toml
dependencies = ["phopymnehelper", ...]
[tool.uv.sources]
phopymnehelper = { path = "../PhoPyMNEHelper", editable = true }
```

Add the twin the same way:

```toml
dependencies = ["phopymnehelper", "phopybehavioralhelper", ...]
[tool.uv.sources]
phopymnehelper = { path = "../PhoPyMNEHelper", editable = true }
phopybehavioralhelper = { path = "../PhoPyBehavioralHelper", editable = true }
```

Public PhoPyMNEHelper stays unchanged for v1. Private nodes register into the same `DEFAULT_REGISTRY` used by [`EEGComputationRegistryHelper`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\analysis\computations\eeg_registry.py) / [`SessionComputationRegistry.discover_modules`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\analysis\computations\session_computation.py). Opt-in via existing PODM `extra_goals` — do not add private ids to public `EEG_COMPUTATION_IDS_ORDERED`.

```mermaid
flowchart LR
  subgraph public [Public]
    MNE[phopymnehelper]
  end
  subgraph private [Private GitHub]
    BH[phopybehavioralhelper]
    YAML[config/routines YAML]
  end
  Offline[PhoOfflineEEGAnalysis PODM]
  Timeline[pyPhoTimeline]
  MCP[pho-behavioral-mcp]
  BH --> MNE
  YAML --> BH
  Offline --> MNE
  Offline --> BH
  Timeline --> MNE
  Timeline --> BH
  MCP --> MNE
  MCP --> BH
```

## Private repo layout

Create at `ACTIVE_DEV/PhoPyBehavioralHelper/`:

```
PhoPyBehavioralHelper/
  pyproject.toml                 # name=phopybehavioralhelper; deps=[phopymnehelper]; hatchling
  README.md
  config/routines/
    routines.yaml                # California + BrinGrass + bindings + rules
  src/phopybehavioralhelper/
    __init__.py
    analysis/computations/
      private_registry.py       # ensure_private_nodes() → discover_modules(...)
      specific/                  # SpecificComputationBase subclasses
    routines/
      model.py                   # Routine, PeriodBlock, Binding, ClassificationRule
      timeparse.py               # 12h a/p parse/format; overnight wrap
      cascade.py                 # extends + period override + subsequent shift
      resolve.py                 # active_routine(date), expand_day, period_at(hard|fuzzy)
      catalog.py                 # load YAML; default = package config/
      rules.py                   # validate + evaluate period/duration predicates
    bootstrap.py                 # ensure_private_nodes() + load catalog
  tests/
    test_cascade_bringrass.py
    test_period_fuzzy.py
    test_weekday_binding.py
```

`pyproject.toml`: `requires-python = ">=3.10,<3.12"`, hatchling, `[tool.uv.sources] phopymnehelper = { path = "../PhoPyMNEHelper", editable = true }`.

GitHub: private repo. Branches: default `master`, day-to-day `develop` (match PhoPyMNEHelper).

## Routines / variants (in this package)

`config/routines/routines.yaml` (`format: pho.routines.v1`):

1. **Routine templates** — ordered contiguous period blocks; `extends` + named period override with **cascade subsequent** (BrinGrass: dinner `7:30p–8:30p` → evening blocks slide by Δend; preceding block end snaps to new dinner start).
2. **Bindings** — date range + weekday → active template.
3. **Classification rules** — e.g. `period=sleep` + signal predicate + `duration_gte_minutes=30` → state `binge`.

Fuzzy: catalog-level `fuzzy_minutes` (~15); `period_at(..., mode="fuzzy")` for classification; hard edges for display/PODM. Times: 12-hour a/p; timezone `America/Los_Angeles`.

## Consumer wiring

1. **Offline, MCP, Timeline** — add `phopybehavioralhelper` dep + uv source; call `phopybehavioralhelper.bootstrap.ensure_loaded()` once at startup.
2. **PODM** — resolve/persist `routine_id` / `routine_name` per `recording_day_date`; calendar shows active template.
3. **pho-behavioral-mcp** — enrich DuckDB `sessions` with routine fields + period at session start; expose `routines` / `routine_days` for `eeg_offline_query`. MCP stays read-only on PODM stores; YAML owned by PhoPyBehavioralHelper.
4. **pyPhoTimeline** — dep only in v1 (import path for later private tracks).

## Non-goals for v1

- No public PhoPyMNEHelper API changes.
- No PEP 621 entry-point plugins yet (explicit `ensure_private_nodes`).
- No personal routines in any public repo.

## Implementation order

1. Scaffold PhoPyBehavioralHelper + `uv sync` against sibling PhoPyMNEHelper.
2. Routines YAML + library (cascade, fuzzy, bindings, rules).
3. `private_registry` / `bootstrap`.
4. Wire Offline + MCP (+ Timeline dep); PODM columns; MCP DuckDB enrichment.
5. Tests: BrinGrass cascade, overnight sleep, fuzzy edges, weekday binding.