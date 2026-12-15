---
name: Named routines convention
overview: Define a YAML-backed routine catalog with inheritance/cascade for weekly variants (California → BrinGrass), fuzzy period matching, and a separate classification-rule layer — then wire period/routine labels into PODM and pho-behavioral-mcp.
todos:
  - id: schema-yaml
    content: Add pho.routines.v1 YAML schema + California/BrinGrass example under config/routines/
    status: pending
  - id: library-core
    content: "Implement routines package: parse 12h times, inherit+cascade, expand_day, period_at (hard+fuzzy), active_routine"
    status: pending
  - id: rules-layer
    content: Add classification rules schema + validator; stub/minimal evaluator for period+duration predicates
    status: pending
  - id: podm-wire
    content: "PODM: resolve routine per day; persist routine_id/name; surface on calendar/day view"
    status: pending
  - id: mcp-wire
    content: "MCP: enrich sessions DuckDB with routine/period; expose routines tables + rule-aware helpers"
    status: pending
  - id: tests
    content: Unit tests for cascade (BrinGrass), overnight sleep wrap, fuzzy edges, weekday binding
    status: pending
isProject: false
---

# Named routines + classification convention (MCP + PODM)