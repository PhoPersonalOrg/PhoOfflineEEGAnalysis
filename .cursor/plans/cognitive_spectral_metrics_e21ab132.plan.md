---
name: Cognitive spectral metrics
overview: Implement the note’s core longitudinal cognitive spectral metrics (aperiodic 1/f exponent+offset, IAF, absolute alpha/beta ratio, posterior alpha suppression) in PhoPyMNEHelper with IRASA for live sliding windows and full specparam for offline/batch, then wire timeline tracks and Offline session-summary / Batch Lab comparison.
todos:
  - id: helper-irasa-core
    content: "Add cognitive_spectral.py: posterior picks, IRASA fits, IAF, alpha/beta, alpha suppression, shared series dict + from_detailed_df"
    status: completed
  - id: helper-specparam-dag
    content: uv add specparam; CognitiveSpectralComputation DAG node (method=specparam default); register + EEG_COMPUTATION_IDS_ORDERED; apply_*_to_timeline; unit tests
    status: completed
  - id: timeline-tracks
    content: CognitiveSpectralTrackDatasource + renderer, Live IRASA datasource, MainTimelineWindow menu/handlers, MEASURES.md
    status: completed
  - id: offline-batch
    content: session_summaries scalars, artifact_store arrays, Batch Lab viewer, weekday FOCUS_METRICS, smoke tests
    status: completed
isProject: false
---

# Longitudinal Cognitive Spectral Metrics

## Locked decisions
- **v1 metrics:** aperiodic exponent + offset, IAF, absolute alpha/beta ratio, posterior alpha suppression (vs session baseline). Skip FAA and task ERPs for now. FMT / mental-states / theta-delta remain as-is.
- **Backends:** **IRASA** (scipy-only) for live/timeline viewport; **`specparam`** (FOOOF successor) for offline DAG / batch. Shared output schema so consumers are backend-agnostic.
- **Emotiv montage:** posterior ROI = `O1/O2/P7/P8`; IAF + aperiodic + alpha ERD from that ROI; alpha/beta absolute powers from the same ROI; IAF-anchored bands (`theta≈IAF−6…IAF−2`, `alpha≈IAF±2`, `beta≈IAF+2…30`) after a session IAF estimate exists.

```mermaid
flowchart TB
  raw[EEG Raw or live buffer]
  subgraph helper [PhoPyMNEHelper]
    irasa[IRASA sliding windows]
    sp[specparam per window]
    unify[Shared metric dict]
    raw --> irasa
    raw --> sp
    irasa --> unify
    sp --> unify
  end
  subgraph live [pyPhoTimeline]
    liveTrack[LiveCognitiveSpectralTrack]
    offlineTrack[CognitiveSpectralTrack]
  end
  subgraph batch [PhoOfflineEEGAnalysis]
    dag[DAG node cognitive_spectral]
    csv[session_summaries.csv]
    lab[Batch Lab viewer]
  end
  unify --> liveTrack
  unify --> offlineTrack
  unify --> dag
  dag --> csv
  dag --> lab
```

## 1. PhoPyMNEHelper — core computation

### Dependencies
- Add `specparam` via `uv add specparam` in [PhoPyMNEHelper/pyproject.toml](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\pyproject.toml). IRASA stays scipy/numpy only (no new live deps).

### New modules (mirror FMT / manifold pattern)
- Helper: [`analysis/computations/cognitive_spectral.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\analysis\computations\cognitive_spectral.py)
  - `resolve_posterior_channel_picks(raw)` (Epoc X posterior set + fallbacks)
  - `estimate_iaf_hz(freqs, psd, …)` (peak in 7–14 Hz on periodic or residual spectrum)
  - `fit_irasa_window(...)` → exponent, offset, periodic residual PSD
  - `fit_specparam_window(...)` → exponent, offset, peak freqs/powers (aperiodic-corrected)
  - `compute_cognitive_spectral_series(raw, *, method="irasa"|"specparam", window_sec, step_sec, …) -> dict`
  - `compute_cognitive_spectral_from_detailed_df(...)` for live viewport recompute
  - Baseline alpha: mean posterior alpha over first `baseline_sec` (default 120s) or EO/EC annotation intervals when present → `posterior_alpha_suppression_db = 10*log10(alpha / baseline_alpha)`
- DAG wrapper: [`specific/cognitive_spectral_computation.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\analysis\computations\specific\cognitive_spectral_computation.py)
  - `computation_id = "cognitive_spectral"`, `version = "1"`, `artifact_kind = stream`
  - Default `method="specparam"` for offline DAG
  - Motion / optional autoreject masking reused from FMT / theta-delta helpers where practical
  - `apply_cognitive_spectral_to_timeline(...)` (live vs historical branch like mental states)

### Shared stream result schema
```python
{
  "times": np.ndarray,
  "aperiodic_exponent": np.ndarray,
  "aperiodic_offset": np.ndarray,
  "iaf_hz": np.ndarray,
  "alpha_power": np.ndarray,
  "beta_power": np.ndarray,
  "alpha_beta_ratio": np.ndarray,
  "posterior_alpha_suppression_db": np.ndarray,
  "session_iaf_hz": float,
  "baseline_alpha_power": float,
  "method": "irasa" | "specparam",
  "n_windows": int,
  "n_valid_windows": int,
  "params": dict,
  "t0_unix": Optional[float],
  "channel_names": list[str],
}
```

### Registry
Update [`eeg_registry.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\analysis\computations\eeg_registry.py):
- Register `CognitiveSpectralComputation`
- Append `"cognitive_spectral"` to `EEG_COMPUTATION_IDS_ORDERED` so ODM batch runs it by default (same approach as manifold)
- Export from [`computations/__init__.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\analysis\computations\__init__.py)

### Tests
- Synthetic RawArray with known 1/f + alpha peak: IRASA and specparam recover plausible exponent/IAF
- Dict key / finite-output assertions (template: `tests/test_frontal_midline_theta.py`)

## 2. pyPhoTimeline — live + offline visualization

Follow FMT / mental-states wiring:

| Piece | Location |
|-------|----------|
| Track key + datasource | [`eeg.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\specific\eeg.py) — `CognitiveSpectralTrackDatasource`, multi-line `DetailRenderer` (exponent, IAF, alpha/beta, alpha suppression; independent Y scales or selectable primary metric with secondary overlays) |
| Live | [`lsl.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\specific\lsl.py) — `LiveCognitiveSpectralTrackDatasource.fetch_viewport_data` → **always IRASA** via `compute_cognitive_spectral_from_detailed_df(..., method="irasa")` |
| Apply | PhoPyMNEHelper `apply_cognitive_spectral_to_timeline` (live: create Live* without precompute; offline: use result dict) |
| Menu | [`MainTimelineWindow.ui`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\TimelineWindow\MainTimelineWindow.ui) + [`MainTimelineWindow.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\TimelineWindow\MainTimelineWindow.py) `_on_add_cognitive_spectral_track` via `_run_add_track_async`; update candidate-EEG filters / `_sync_add_track_actions_enabled` |
| Docs | Brief entry in [`MEASURES.md`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\MEASURES.md) |

Offline Add Track uses async compute with `method="specparam"` (full session raws). Live path never calls specparam.

## 3. PhoOfflineEEGAnalysis — batch + comparison

- **Batch run:** automatic once node is in `EEG_COMPUTATION_IDS_ORDERED` (ODM `process_XDFs_main` / recipe already runs ordered goals).
- **Summary CSV:** extend `compute_session_summary_metrics` / `compute_one_session_summary_row` in [`main_analyze_run.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\main_analyze_run.py) with session scalars, e.g.:
  - `cog_session_iaf_hz`, `cog_aperiodic_exponent_mean/std`, `cog_alpha_beta_ratio_mean`, `cog_alpha_suppression_mean_db`, `cog_n_windows`
- **Artifacts:** extend [`batch_lab/artifact_store.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\batch_lab\artifact_store.py) to persist the cognitive series arrays (not only manifold `embedding`).
- **Batch Lab viewer:** new [`batch_lab/viewers/cognitive_spectral.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\batch_lab\viewers\cognitive_spectral.py) registered like manifold — cross-session overlay of exponent / IAF / alpha-beta / suppression.
- **Weekday comparison:** add the new CSV columns to `FOCUS_METRICS` (or equivalent) in [`run_monday_friday_within_day_analysis.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\run_monday_friday_within_day_analysis.py) / [`weekday_pair_comparison.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\analysis\weekday_pair_comparison.py) so longitudinal paired plots include them.
- **Tests:** unit coverage for recipe recognition of `cognitive_spectral`; light Batch Lab load test if manifold has a parallel.

## 4. Implementation order
1. IRASA + shared series API + unit tests  
2. specparam offline path + DAG node + registry  
3. Timeline offline track + menu  
4. Live IRASA track  
5. Offline summary CSV + artifact store + Batch Lab viewer + weekday metrics list  

## Out of scope
- FAA, MSE, task-locked ERPs  
- Replacing mental-states / FMT  
- Auto EO/EC protocol enforcement (use annotations when present; otherwise early-session baseline)  
- Making IRASA and specparam numeric outputs identical (document expected small method bias; longitudinal comparisons stay within-method)
