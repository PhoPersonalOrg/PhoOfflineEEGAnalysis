---
name: Async computation catalog
overview: Add an on-demand job queue to pho-behavioral-mcp that runs live buffer analyses in-process and the full PhoOfflineEEGAnalysis batch pipeline as a subprocess, then indexes each run in this server’s own catalog for later tools.
todos:
  - id: pipeline-result-json
    content: Add --result-json and per-step artifact entries to run_batch_pipeline.py
    status: completed
  - id: catalog-worker
    content: Add computation_catalog.sqlite, single worker, enqueue/cancel/reuse, and ComputationsConfig
    status: completed
  - id: pipeline-subprocess
    content: Allowlisted uv subprocess for the full batch, with preflight for transcript steps and explicit windows
    status: completed
  - id: live-jobs
    content: On-demand live analyses (spectrogram, manifold, mental states, heart rate, jaw clench, cognitive spectral) saved under state_dir
    status: completed
  - id: mcp-tools-docs
    content: Register computations tools, update AGENTS.md/README/check, and add queue plus live tests
    status: completed
isProject: false
---

# Async computation catalog

Jobs run only when a tool enqueues them. Nothing walks the archive on its own. The MCP process stays out of PhoOfflineEEGAnalysis’s import graph and does not open `SessionCatalog` or `SessionFeatureStore`. The pipeline child is the writer of PODM, media, transcript, behavior, screen, interaction, and binge outputs. This server records pointers and small summaries under `state_dir`.

```mermaid
flowchart LR
  tool[computations_enqueue] --> queue[state_dir catalog]
  queue --> worker[single worker thread]
  worker --> live[in-process live analyses]
  worker --> uv["uv run run_batch_pipeline.py"]
  live --> owned["state_dir/computation_results"]
  uv --> foreign[pipeline-owned outputs]
  foreign --> index[artifact index]
  owned --> index
  index --> later[computations_results]
```

## Job catalog

New SQLite file `state_dir/computation_catalog.sqlite` (same ownership rule as `live_features.sqlite`):

- `jobs`: `job_id`, `kind` (`pipeline` or `live`), `params_json`, `params_digest`, `status` (`queued`, `running`, `succeeded`, `failed`, `cancelled`, `interrupted`), timestamps, `exit_code`, `error`, `log_path`, `pid`
- `artifacts`: `job_id`, `domain`, `analysis_id`, `target_key` (local day, xdf path, or live window), `kind`, `path`, `summary_json`

One worker thread, started from the new provider and stopped in `close_runtimes`. On startup, rows left `running` become `interrupted` (a bridge fallback process dies with the client; durable work needs `pho-behavioral-mcp serve`). Identical params return the existing succeeded job when its artifact paths are still present; `force=true` always queues a new run. Cancel kills that job’s process tree and marks it `cancelled`. A killed `compute` can leave a PODM session in `computing`; this server will not rewrite that catalog. The next `compute` job for the same window is the recovery.

Enqueue requires an explicit window. `days` above `computations.max_days` (default 31) is rejected unless `confirm_long_window=true`. The pipeline CLI’s implicit 92-day default is not used.

## Offline: full batch via subprocess

Allowlisted argv only, no shell. From [PhoOfflineEEGAnalysis/run_batch_pipeline.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\run_batch_pipeline.py):

`uv run --project <PhoOfflineEEGAnalysis> --frozen python run_batch_pipeline.py <command> ... --result-json <job path>`

Commands: `status`, `all`, and each name in `ALL_STEPS` (`discover`, `media`, `transcribe`, `transcripts-lsl`, `transcripts-db`, `backfill`, `compute`, `binge`, `behavior`, `screen`, `interaction`, `run`). `clear-cache` is not exposed. `preset=full` means `all` plus `--also transcribe,transcripts-lsl,behavior,screen,interaction`. `transcribe` and `transcripts-lsl` are refused at enqueue unless `computations.transcribe_formats` / `transcript_recordings_dirs` are set. `--outputs-root` is passed only when `eeg_offline.spectrogram_outputs_root` is set; otherwise the pipeline keeps its own default. Workers default to 1 (`computations.pipeline_workers`). The child is dropped to below-normal priority via `psutil` after spawn.

Small change in `run_batch_pipeline.py`:

- Common flag `--result-json PATH`. `main` writes the summary list it already builds (`step`, `ok`, `seconds`, `info`), including on failure.
- Each step’s returned `info` gains an `artifacts` list of `{domain, analysis_id, target_key, kind, path, summary}` from objects the step already has: transcript db and counts, summary CSV / NPZ counts, cross-session `output_dir`, behavior / interaction / binge day dirs and `manifest.json`, screen cache root plus `(day, monitor)` node names. Summaries stay small (counts, status, paths). No parquet or pickle bodies in that JSON.

The MCP indexer inserts those artifact rows and records file size and mtime. It does not read parquet, NPZ arrays, or screen-cache pickles. Later EEG reads keep using the existing `eeg_offline_*` tools; the new index is how behavior, screen, interaction, binge, transcripts, and cross-session outputs are found.

## Live: on-demand buffer analyses

Same queue, `kind=live`. These run inside this process from the existing LSL rings in [collector.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pho-behavioral-mcp\src\pho_behavioral_mcp\live\collector.py), using PhoPyMNEHelper’s `*_from_detailed_df` helpers where they exist:

- `spectrogram` (current SciPy path)
- `manifold` (`compute_eeg_manifold_from_detailed_df`)
- `mental_states`
- `heart_rate`
- `jaw_clench`
- `cognitive_spectral`

`analysis_id=all` runs that set on one window. Theta/delta sleep intrusion and frontal midline theta need `mne.Raw`, so they stay on the offline `compute` step. Raw-window cap stays ~90 minutes. Each result is written under `state_dir/computation_results/live/<analysis_id>/<t0>_<t1>/` as `summary.json`, `series.npz`, and `preview.png` when the analysis already draws one. Numeric spectrogram and manifold cores move into a shared helper so the existing image tools and the job write the same numbers. The 1 Hz feature loop is unchanged.

## Tools

New provider `computations` in [providers/__init__.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pho-behavioral-mcp\src\pho_behavioral_mcp\providers\__init__.py), listed last in [config/pho_behavioral_mcp.yaml](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pho-behavioral-mcp\config\pho_behavioral_mcp.yaml). New `ComputationsConfig` on [config.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pho-behavioral-mcp\src\pho_behavioral_mcp\config.py): `max_days`, `pipeline_workers`, `whisper_repo`, `transcript_db`, `arm_configs`, `transcribe_formats`, `transcript_recordings_dirs`, `result_retention_days`.

- `computations_list` — steps, presets, live analysis ids, and which transcript settings are missing
- `computations_enqueue` — returns a job id immediately
- `computations_jobs` / `computations_job` — status, step summary, short log tail; times in 12-hour local form
- `computations_cancel`
- `computations_results` / `computations_result` — catalog lookup; CSV previews are row-capped; images returned for live PNGs

Update the server instructions in [server.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pho-behavioral-mcp\src\pho_behavioral_mcp\server.py), [AGENTS.md](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pho-behavioral-mcp\AGENTS.md), and [README.md](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pho-behavioral-mcp\README.md): tools may start the pipeline subprocess; foreign stores stay read-only from this process; the job catalog lives under `state_dir`. `pho-behavioral-mcp check` prints queue depth and the last job.

## Tests

[tests/test_computations.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pho-behavioral-mcp\tests\test_computations.py): enqueue and digest reuse, long-window rejection, missing transcribe config, worker against a fake runner that writes a sample `--result-json`, indexer rows, cancel, and a live job on `SyntheticEmotiv` that writes only `state_dir`. Existing offline hash tests stay as they are. A small parser test in PhoOfflineEEGAnalysis checks that `--result-json` is accepted and a failed/successful summary document is written without running a real session.
