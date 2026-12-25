---
name: EEG laterality trends
overview: Measure homologous-pair EEG laterality with low-signal electrodes excluded from each pair, then test whether time-of-day and across-day trends remain after contact-quality imbalance is partialled out. Existing session summaries and mixed-hemisphere spectrograms cannot answer this.
todos:
  - id: score-fn
    content: Add pairwise epoch-gated ln(R)-ln(L) scoring plus CQ residualization, with synthetic tests for unilateral dropout
    status: completed
  - id: extract-store
    content: Extract per-session pair scores from EEG + eQuality XDF streams into feature set lateralization_v1
    status: completed
  - id: trends
    content: Register a cross-session trend analysis (hour, weekday, wake, within-session) with and without CQ covariates
    status: completed
  - id: run-report
    content: Run on sessions that have both EEG and eQuality and report which laterality trends survive the quality control
    status: completed
isProject: false
---

# EEG L/R laterality with low-signal control

## What the literature supports

The standard frontal alpha asymmetry score is **ln(right alpha) − ln(left alpha)** on a homologous pair, after power is averaged across artifact-free epochs and only then log-transformed (Smith, Reznik, Stewart, and Allen, 2017, [primer](https://pmc.ncbi.nlm.nih.gov/articles/PMC6449497/); Allen, Coan, and Nazarian, 2004). A positive score means relatively less left alpha, which is read as relatively greater left cortical activity. That reading is for alpha only. Theta and beta log-ratios are descriptive laterality, not the same “activity” index.

For a 14-channel Emotiv EPOC X, the usable rule from wearable FAA work is **pairwise deletion, not interpolation** (Ramsøy et al., 2018, [Emotiv F3/F4 study](https://pmc.ncbi.nlm.nih.gov/articles/PMC5890093/)):

- Keep an epoch only when **both** electrodes of the pair have usable contact. Ramsøy required about 95% good samples on F3 and F4 for the whole recording and dropped everyone else. On long ambulatory recordings, apply that gate **per epoch** and then require a minimum fraction of valid epochs for a session score.
- Do not interpolate the missing side of a pair. A filled-in channel is a blend of its neighbors and shrinks or invents laterality. Smith et al. also warn that current-source density is a poor fit below a dense cap (~60 channels) and that systematic interpolation plus CSD attenuates the site.
- Do not average-rereference after dropping channels on only one side. EPOC is already referenced to CMS/DRL. An average reference over an unbalanced set of surviving channels puts the missing hemisphere back into every remaining site.
- F7/F8 are more muscle-prone than F3/F4; papers drop them when artifact rates are high rather than pooling them into the frontal score.
- (R − L) / (R + L) is a secondary, scale-free index. It runs toward ±1 when one side falls to the noise floor, so it is only meaningful **after** the both-sides-good gate. The current helper in [`fatigue_analysis.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\analysis\computations\specific\fatigue_analysis.py) uses that ratio with no quality gate.

Statistical control is the second step, not a substitute for the gate. Contact quality on this headset is a continuous 0–4 score ([`epocx_legacy_cq.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoPyMNEHelper\src\phopymnehelper\epocx_legacy_cq.py)). Even among epochs that pass the threshold, a higher score on one side can still tilt power. Fit the session laterality on the time trend **with and without** covariates `CQ_right − CQ_left`, `min(CQ_left, CQ_right)`, and log total alpha (skull/global-power stand-in from the Allen residualization idea). Also check whether the fraction of valid epochs itself trends with time; a laterality “trend” that tracks coverage is missingness, not physiology. Towers and Allen (2006) make the same point for residual artifacts that survive a first pass and still bias the mean asymmetry.

## Why current artifacts cannot be reused as-is

- [`session_summary_v1`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\analysis\cross_session\metrics.py) is a whole-head relative-power summary (alpha, theta, beta, ratios). It has no left/right split. The catalog has 1299 sessions; only a small subset has those scalars.
- Timeline spectrogram groups mix hemispheres. Left/right groups are commented out; live groups are `Frontal` (AF3…F4) and `Posterior` (T7…O2) in [`eeg.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\pyPhoTimeline\pypho_timeline\rendering\datasources\specific\eeg.py) around the `EMOTIV_EPOC_X_SPECTROGRAM_GROUPS` list.
- Quality masking sets bad samples to NaN, then `nanmean` across channels drops that channel from the group mean for those bins. On a mixed L/R group, losing a left electrode makes the trace look more right-sided. Exported `*spectrograms_*.npz` files are that average (`s0_Sxx`), so they are the wrong input.
- Per-channel `Sxx` in the pyPhoTimeline HDF5 feature store is the right spectral shape `(channels, freqs, times)`, but it does not store the continuous CQ series needed for the regression control, and NaNs already bake in whatever `min_quality_to_keep` was used (2.0 on the dataframe path, 3.0 on the session spectrogram path).

```mermaid
flowchart LR
  xdf[XDF EEG plus eQuality]
  epochs[Epochs per homologous pair]
  gate[Both sides CQ and amplitude OK]
  power[Mean alpha power then ln R minus ln L]
  store[lateralization_v1]
  trends[Time of day weekday wake and within session]
  resid[Refit trend with CQ imbalance]
  xdf --> epochs --> gate --> power --> store --> trends --> resid
```

## Score definition

Homologous EPOC X pairs, reported separately:

- Primary frontal: F3/F4
- Secondary frontal: AF3/AF4
- Muscle-sensitive frontal: F7/F8
- Frontocentral: FC5/FC6
- Temporal: T7/T8
- Parietal: P7/P8
- Occipital: O1/O2 (expect the most dropout; Ramsøy saw ~40–50% good on O1/O2)

For each pair, split the session into ~2 s epochs (Welch, 1–40 Hz). An epoch counts only if both channels have CQ ≥ 2 for at least 80% of samples in the epoch, neither channel is flat or an extreme amplitude outlier, and the epoch does not fall in an existing motion-bad interval. Session alpha laterality is `ln(mean alpha_R) − ln(mean alpha_L)` over valid epochs, alpha = 8–13 Hz, matching the bands already in `band_masks`. Store the same log-ratio for theta and beta as secondary columns. Also store `n_valid_epochs`, `valid_fraction`, mean CQ on each side, and `cq_imbalance`. A session pair is missing when valid epochs fall below a fixed floor (on the order of 30 epochs, ~1 minute), rather than imputed.

Do not pool pairs into one hemisphere mean unless the same pairs are valid on both sides. A coverage-weighted mean of the pair log-ratios is optional and secondary to F3/F4.

## Implementation

- Pure scoring in PhoOfflineEEGAnalysis, new module next to the cross-session metrics (epoch gate, log-ratio, residualization). Synthetic tests: equal power → 0; one side all low-CQ → NaN, not ±1; CQ imbalance covariate removes a fake trend that was planted only in the quality series.
- Extractor that loads each session’s EEG and `Epoc X eQuality` the same way the timeline already pairs them (`compute_quality_masked_eeg` / XDF modality detection in PhoPyMNEHelper), writes scalars into the existing [`SessionFeatureStore`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\analysis\cross_session\feature_store.py) as feature set `lateralization_v1`. No new SQLite schema.
- Registered cross-session analysis, same pattern as [`weekday_linear_trend.py`](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\analysis\cross_session\analyses\weekday_linear_trend.py): tables for local hour (labels like `8:55a`), weekday, calendar day, and hours since wake-period start, plus early-vs-late within the session. For each series, report the slope alone and the slope after residualizing on `cq_imbalance`, `min_cq`, and log total alpha. Flag pairs where `valid_fraction` correlates with the time axis.
- First run on catalog sessions that actually contain both EEG and eQuality (not the 1180+ still only `discovered`). Report n sessions, per-pair coverage, and which trends survive the CQ covariates. Occipital results stay descriptive if coverage is thin.

Interpretation caveat to keep in the result tables: this is one person, referenced to CMS/DRL, no eyes-open/closed marker, and alpha laterality here is a signal description, not an approach/withdrawal claim.
