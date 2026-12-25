---
name: Epoc X inverse solver
overview: Use the phohale-2023 TI-Toolbox head model and its sibling Brainstorm inverse kernel to map decoded Epoc X EEG onto cortex and DK regions, then show that activity in a pyPhoTimeline dock that updates live and at the offline playhead.
todos:
  - id: solver-helper
    content: Add PhoPyMNEHelper loader for the 2023 headmodel/kernel, apply sLORETA to EEG windows, and reduce to source-power and DK regions
    status: completed
  - id: study-folder
    content: Create analyses/epocx-ti-inverse-source with README, prompts, params, and run.py that imports the shared solver
    status: completed
  - id: timeline-viz
    content: Add pyPhoTimeline inverse-source dock, live/playhead controller, and main-window action
    status: completed
  - id: tests-verify
    content: Add unit tests, run the study script on a short window, and verify live and offline dock updates
    status: completed
isProject: false
---

# Epoc X TI-Toolbox inverse solver and brain visualization

## Inverse location

The user-specified file is the 2023 head model:

[`/Users/pho/University of Michigan Dropbox/Pho Hale/Personal/PROJECT/derivatives/eeg-inverse/sub-phohale-2023/headmodel.mat`](/Users/pho/University of Michigan Dropbox/Pho Hale/Personal/PROJECT/derivatives/eeg-inverse/sub-phohale-2023/headmodel.mat)

Inspected contents:

- `Gain` `(14, 60000)` — SimNIBS FEM forward, 20,000 sources × 3 orientations
- `ChannelNames`: `AF3 F7 F3 FC5 T7 P7 O1 O2 P8 T8 FC6 F4 F8 AF4`
- `GridLoc` / `VerticesMRI` `(20000, 3)`, `Faces` `(39992, 3)`, `nLeft=10000`
- Comment: `SimNIBS FEM (TI-Toolbox)`

That `.mat` is the forward model. The inverse operators computed from it are in the sibling file:

[`.../sub-phohale-2023/kernel.mat`](/Users/pho/University of Michigan Dropbox/Pho Hale/Personal/PROJECT/derivatives/eeg-inverse/sub-phohale-2023/kernel.mat)

- `Kernel_sloreta`, `Kernel_dspm2018`, `Kernel_amplitude`: each `(20000, 14)`, finite
- `SourceOrient=fixed`, `nComponents=1`
- Same channel order and cortex geometry as the head model

Default subject: **phohale-2023**. Default measure: **sLORETA**, matching the existing `eeg_brain_map.py` / `map_recording.py` tools. Apply `Kernel_sloreta @ data_volts`. The kernel already includes average reference, so incoming EEG may use any reference.

Other heads (`sub-phohale`, `sub-phohale-2019`) also now have `headmodel.mat` and `kernel.mat`; they stay selectable in `params.json`.

pyPhoTimeline already has a 3D scalp topography dock and an unwired fsaverage source widget that inverts channel power. The new path applies the loaded 2023 kernel to **voltage**, then displays source power.

## Architecture

```mermaid
flowchart LR
  eeg[EpocX_EEG_LSL_or_XDF]
  hm[headmodel_mat_2023]
  kernel[kernel_mat_2023]
  solver[PhoPyMNEHelper_inverse]
  regions[DK_region_power]
  dock[Timeline_brain_dock]
  eeg --> solver
  hm --> solver
  kernel --> solver
  solver --> regions
  solver --> dock
  regions --> dock
```

Live: latest EEG window from the ring buffer. Offline: EEG window ending at the playhead (viewport midpoint, same convention as the manifold browser).

## Shared solver (PhoPyMNEHelper)

Add [`src/phopymnehelper/analysis/eeg_inverse.py`](/Users/pho/repo/EmotivEpocRepos2025/ACTIVE_DEV/PhoPyMNEHelper/src/phopymnehelper/analysis/eeg_inverse.py) with single-line signatures:

- Default paths: the 2023 `headmodel.mat` above and sibling `kernel.mat`. Override with env `PHO_EEG_HEADMODEL_MAT` / `PHO_EEG_INVERSE_KERNEL`. Windows uses the same PROJECT-relative `derivatives/eeg-inverse/sub-phohale-2023/` files. Never hardcode a drive letter on Darwin.
- Load geometry and channel names from `headmodel.mat`. Load `Kernel_sloreta` from `kernel.mat`. Reorder incoming EEG to `ChannelNames`. Convert to volts using the same unit heuristics as `eeg_brain_map.py`.
- Apply `Kernel_sloreta @ data` to a short window; display source RMS or band power.
- Cortex mesh from `VerticesMRI` / `Faces` / `nLeft`. Region labels: nearest DK assignment on that mesh, or subject annot if present.

Do not recompute the leadfield or Brainstorm kernels. Copy the small load/apply contract into PhoPyMNEHelper rather than importing the Dropbox scripts at runtime.

## Study folder (PhoPyBehavioralHelper)

Create [`analyses/epocx-ti-inverse-source/`](/Users/pho/repo/EmotivEpocRepos2025/ACTIVE_DEV/PhoPyBehavioralHelper/analyses/epocx-ti-inverse-source/) with `README.md`, `prompts.md` (user messages verbatim, including the 2023 headmodel path), `params.json` (headmodel path, kernel path, subject `phohale-2023`, measure `sloreta`), `run.py`. `run.py` loads one recording window, runs the shared solver, writes region CSV + a static cortex snapshot.

## Visualization (pyPhoTimeline)

Mirror the existing 3D topography dock:

- New widget: 2023 subject cortex colored by inverse activity, plus a compact DK region bar/table.
- New controller: live ring-buffer updates and offline playhead/viewport updates, throttled (~2–5 Hz). Pass **raw EEG windows**, not per-channel power.
- Wire `add_eeg_inverse_source_dock` and a main-window action beside "3D EEG Topography...".
- Works in both live and offline timeline sessions.

## Checks

- Unit tests: 2023 channel order, `Kernel_sloreta @ (14, n_times)` shape `(20000, n_times)`, live vs playhead window selection.
- `run.py` on a short recording produces finite region values and a cortex image.
- Manual: live timeline dock updates; offline dock follows playhead/viewport.
- Document limits: 14 electrodes, relative sLORETA units, identity noise covariance, 2023 head model.

No PODM/cohort registration in this pass. The 2023 `headmodel.mat` and `kernel.mat` are on disk, so implementation can start after plan approval.
