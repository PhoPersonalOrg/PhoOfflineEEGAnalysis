---
name: Finish behavioral MCP
overview: "Confirm scope for finishing pho-behavioral-mcp: either ship-polish the existing EEG live/offline server, or also add the deferred InteractionEvents provider now that that pipeline exists and the LSL stream is live."
todos: []
isProject: false
---

# Finish pho-behavioral-mcp — scope check

## Current state

- **EEG MCP is mostly complete:** `eeg_live_*` + `eeg_offline_*` tools, CLI (`serve` / `bridge` / `check` / `claude-config`), synthetic tests, docs images.
- **Known blocker:** `tests/test_live.py::test_live_tools_end_to_end` fails when real Emotiv outlets are present — with `accept_test_streams: true` the collector still binds the first matching live `Epoc X` instead of `PBM_TEST …`, so alpha assertions fail.
- **Not wired into Cursor yet:** `~/.cursor/mcp.json` has no `pho-behavioral` entry (Claude desktop config also absent).
- **Deferred domain:** Interaction-events plan marked pho-behavioral-mcp provider out of scope; live `InteractionEvents` is currently visible on LSL.

## Please choose scope

Reply with **1** or **2** (or a short variant):

1. **Ship the EEG MCP** — fix test isolation (`accept_test_streams` → only `PBM_TEST*` for single-role streams), register Cursor MCP (`bridge` entry), harden config/docs (empty machine-specific spectrogram root, wake-period README accuracy), verify `pytest` + `check` against your PODM stores.
2. **Ship EEG + add InteractionEvents provider** — everything in (1), plus a new read-only provider over live LSL InteractionEvents and/or offline day parquet from the interaction-events pipeline (query/summary tools parallel to `eeg_live_events` / offline session tools).

Default if you don’t specify: **1** (ship EEG MCP).
