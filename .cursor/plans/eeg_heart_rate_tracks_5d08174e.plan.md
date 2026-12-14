---
name: EEG Heart Rate Tracks
overview: Recover approximate heart rate from Emotiv EEG via ICA cardiogenic-component extraction and QRS peak detection, then expose beat markers + BPM as dual offline/live timeline tracks mirroring the jaw-clench pattern.
todos:
  - id: algo-module
    content: "Implement eeg_heart_rate.py: ICA cardiac IC pick, qrs_detector, IBI/SQI gating, from_raw/from_detailed_df/merged APIs, SpecificComputationBase node"
    status: completed
  - id: register-node
    content: Register eeg_heart_rate in EEGComputationRegistryHelper (opt-in, not default ordered goals)
    status: completed
  - id: offline-track
    content: Add HeartRateTrackDatasource + track key + styled beat overview intervals in eeg.py
    status: completed
  - id: live-track
    content: Add LiveHeartRateTrackDatasource + factory + optional enable_heart_rate live builder hook in lsl.py
    status: completed
  - id: apply-timeline
    content: Implement apply_eeg_heart_rate_to_timeline (live vs offline branches) and dock embed
    status: completed
  - id: ui-menu
    content: Add MainTimelineWindow action, enable sync, candidate filter, _on_add_heart_rate_track
    status: completed
  - id: tests
    content: Synthetic pulse recovery unit test + low-SQI empty result + live DS smoke test
    status: completed
isProject: false
---

# EEG-Approximated Heart Rate (Offline + Live Tracks)

## Goal

Recover approximate heartbeats from EEG alone (no PPG/ECG sensor), then visualize **beat/interval markers + continuous BPM** in offline and live pyPhoTimeline tracks.

Label everywhere as **EEG-approx HR** — this is a cardiogenic-artifact estimate, not a clinical measurement. Emotiv scalp montage often has weak pulse artifact; low-confidence segments must leave BPM empty rather than invent values.

## Algorithm (chosen)

Multi-channel wearable path used in recent EEG-ECG extraction work (ICA + QRS on the cardiac component), with physiological RR constraints from mobile cardiogenic-artifact research (brMEGA / Chiu et al. 2021):

1. **Bandpass** EEG ~0.5–40 Hz (or keep existing cleaned Raw).
2. **ICA** (`mne.preprocessing.ICA`, FastICA/picard if available) on a window of ≥14 Emotiv channels.
3. **Select cardiac IC** by scoring each component:
   - Spectral peak sharpness in **0.67–3.3 Hz** (40–200 BPM)
   - Autocorrelation periodicity in that band
   - Peakiness / kurtosis of candidate beats
4. **Detect beats** on the chosen IC with `mne.preprocessing.ecg.qrs_detector` (bandpass 5–35 Hz inside detector) after polarity normalization.
5. **Physiological gate** (from brMEGA constraints): drop IBIs outside **250 ms–3 s**; require minimum cardiac-IC score (`sqi`).
6. **Outputs**
   - Beat times → overview **markers** (short intervals, ~50–80 ms)
   - Instantaneous BPM: `60 / IBI` at each accepted beat (and optionally linearly resampled for a smooth line)
   - `hr_sqi` / confidence series for gating display

**Live vs offline:** same math. Offline runs on full Raw (chunked if long). Live recomputes on the parent EEG ring-buffer tail (~45–60 s) on a throttle (~1 s), same as `LiveJawClenchTrackDatasource`.

Do **not** port brMEGA (MATLAB/SST/SVM stack). Do **not** rely on MNE `_make_ecg` (MEG-only).

```mermaid
flowchart LR
  EEG[EEG Raw or ring buffer] --> ICA[ICA]
  ICA --> Pick[Score and pick cardiac IC]
  Pick --> QRS[qrs_detector]
  QRS --> Gate[IBI and SQI gate]
  Gate --> Beats[beat_intervals_df]
  Gate --> BPM[detailed_df hr_bpm]
  Beats --> Track[HeartRateTrackDatasource]
  BPM --> Track
```

## Implementation layout (mirror jaw clench)

### 1. Shared computation — PhoPyMNEHelper

New module: [`PhoPyMNEHelper/src/phopymnehelper/analysis/computations/specific/eeg_heart_rate.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\analysis\computations\specific\eeg_heart_rate.py)

Template: [`jaw_clench_probability.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\analysis\computations\specific\jaw_clench_probability.py)

- `EegHeartRateComputation(SpecificComputationBase)`
  - `computation_id = "eeg_heart_rate"`, `version = "1"`, `artifact_kind = stream`
- Core APIs (same three surfaces as jaw):
  - `compute_eeg_heart_rate_from_samples(samples_2d, sfreq, t_unix=...)`
  - `compute_eeg_heart_rate_from_detailed_df(df, channel_names, sfreq, ...)`
  - `compute_eeg_heart_rate_from_raw(raw)` / merged-for-intervals helper
- Return schema:
  - `detailed_df`: `t`, `hr_bpm`, `hr_sqi`
  - `beat_intervals_df`: `t_start`, `t_duration`, `t_end`, `ibi_s`, `hr_bpm`, `hr_sqi`
  - `params`, `n_beats`, `cardiac_ic_index` (when ICA succeeds)
- `apply_eeg_heart_rate_to_timeline(timeline, result=None, *, eeg_name, eeg_ds)` — live branch constructs `LiveHeartRateTrackDatasource`; offline requires `result`

Register in [`eeg_registry.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\analysis\computations\eeg_registry.py). Keep **out of** `EEG_COMPUTATION_IDS_ORDERED` (opt-in via Add Track / recipe `extra_goals`), same as jaw clench.

### 2. Offline + live tracks — pyPhoTimeline

**Offline** in [`.../datasources/specific/eeg.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\specific\eeg.py):

- `heart_rate_track_key_for_eeg_datasource` → `{eeg}_heart_rate`
- `HeartRateTrackDatasource(EEGTrackDatasource)`
  - Continuous: `channel_names=["hr_bpm"]`, Y range ~40–180 (or data-driven with floor/ceiling)
  - Overview: styled short beat intervals from `beat_intervals_df` (distinct color from jaw, e.g. teal)
  - Dock label: `EEG≈HR (BPM)`

**Live** in [`.../datasources/specific/lsl.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\specific\lsl.py):

- `LiveHeartRateTrackDatasource(HeartRateTrackDatasource)` — parent `LiveEEGTrackDatasource`, invalidate on `source_data_changed_signal`
- Throttled recompute (viewport BPM + async beat merge on buffer tail)
- `build_live_heart_rate_datasource(eeg_ds)`
- Optional live flag: `enable_heart_rate` on `TimelineBuilder.build_from_lsl_streams` (default off)

### 3. UI wiring — MainTimelineWindow

Mirror jaw/mental-states in:

- [`MainTimelineWindow.ui`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\TimelineWindow\MainTimelineWindow.ui) — `actionAdd_Heart_Rate_Track` ("Heart Rate (EEG≈)…")
- [`MainTimelineWindow.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\widgets\TimelineWindow\MainTimelineWindow.py)
  - Connect → `_on_add_heart_rate_track`
  - Candidate filter: live EEG or offline EEG with raws; exclude spectrogram / jaw / mental / cognitive / **heart_rate** children
  - Live: immediate `apply_eeg_heart_rate_to_timeline`
  - Offline: async compute then apply

### 4. Offline batch / PODM

No change to default recipe. Node is available for `extra_goals: ["eeg_heart_rate"]` once registered. No MCP tools in this pass.

### 5. Tests

- Unit: synthetic ECG-like pulse mixed into multi-channel noise → recover BPM within tolerance and beat count near ground truth
- Live DS smoke test patterned on jaw tests in [`tests/test_lsl_datasource.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\tests\test_lsl_datasource.py)
- Low-SQI / no-cardiac case returns empty beats and NaN BPM (no crash)

## Caveats (product behavior)

- When ICA finds no plausible cardiac IC, track shows empty/NaN — do not fill with a constant.
- Motion/jaw artifacts can create false peaks; SQI + refractory period + IBI gates mitigate this.
- This is best-effort recovery for research visualization alongside EEG, not validated against simultaneous ECG on this headset yet.