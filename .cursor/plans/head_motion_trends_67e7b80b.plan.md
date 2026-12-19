---
name: Head motion trends
overview: Add a repeatable cross-session analysis that drops headset-off time, uses the rare never-worn recordings as a stillness baseline, and tracks head-movement vigor and stillness over 17 Aug 2026–17 Dec 2026.
todos:
  - id: pure-motion
    content: Add quaternion rate, gravity-removed accel, off-head epoch labels, and bout features with synthetic tests
    status: completed
  - id: extract
    content: Extract head_motion_v1 from on-disk XDFs in 2026-08-17..2026-12-17, including never-worn noise floor and early/late halves
    status: completed
  - id: trends
    content: Register head_motion_trends (calendar, hour, weekday, wake, early vs late, EEG-summary associations) and run it
    status: completed
isProject: false
---

# Head-movement trends, Aug–Dec 2026

## What the recordings actually contain

EPOC X motion in these XDFs is the 10-channel stream `Q0 Q1 Q2 Q3 AccX AccY AccZ MagX MagY MagZ` (usually 32 Hz), already axis-corrected for the headband. There is no gyro channel. Accelerometer samples are in g and include gravity.

- **Angular rate** (the gyro stand-in): angle between successive unit quaternions divided by `dt`, in deg/s. Magnitude only, so axis convention does not matter.
- **Linear acceleration**: rotate the accel vector by the quaternion and subtract 1 g on the world-up axis. Also keep `||a| - 1|` as a check that does not depend on which axis is up.
- Legacy 6-channel files (`Acc*` + `Gyro*`), if any appear, use `GyroX/Y/Z` directly.

Window: local dates **2026-08-17 through 2026-12-17**. The catalog has 322 sessions in that window and **186 XDF files still on disk** (105 already tagged with a Motion chip; many others have no stream chips, so the extractor will open headers). Missing files are skipped. Rows are keyed by full path because Flutter sessions are all named `recording.xdf`.

## Headset-off vs a still head

Stillness alone cannot mean “off,” because a quiet worn headset looks like a headset on the desk. Contact and EEG decide worn vs off. Motion only sets the noise floor.

Per 2 s epoch, using the same XDF loader as [lateralization_extract.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\analysis\cross_session\lateralization_extract.py) (`load_xdf_resilient` with EEG, eQuality, and Motion only):

- **Contact:** fraction of the 14 electrodes with CQ ≥ 1, and median CQ. CQ is recovered with the existing legacy-nibble path.
- **EEG present:** median across channels of the demeaned sample std (raw EPOC sits on a ~4000 µV offset, so the mean is removed first).
- **Off-head epoch:** almost no contact (fewer than 2 electrodes with CQ ≥ 1) and EEG std at the disconnected floor. A worn head that is simply still keeps its EEG and usually some CQ, so it stays in the movement stats.
- **Terminal doff:** a contiguous off-head run that reaches the last sample (the usual case: headset comes off, then recording stops). That suffix is dropped. A mid-session dropout counts only if the same CQ+EEG rule holds for at least ~10 s, so a brief contact glitch is not treated as off-head.
- **Never worn:** off-head for nearly the whole file. These are expected to be few and short. They are listed, excluded from trends, and their `|ω|` and `||a|-1|` distribution is the **desk noise floor**. A movement is a run of at least ~150 ms above that floor (99th percentile of the never-worn epochs, with a small absolute floor if that set is empty or tiny). The run prints this candidate list so a bad threshold is obvious instead of being hard-coded to “about 5.”

```mermaid
flowchart LR
  xdf[XDF EEG CQ Motion] --> epochs[2s epochs]
  epochs --> worn{CQ and EEG present?}
  worn -->|no suffix or sustained| drop[Drop from movement stats]
  worn -->|yes| feats[Bouts on worn samples]
  drop --> desk[Never-worn files set noise floor]
  desk --> feats
  feats --> store[head_motion_v1]
  store --> trends[Calendar hour wake early vs late]
```

## Features on worn time only

Stored as scalars in the session feature store under `head_motion_v1` (same upsert path as `lateralization_v1`):

- **Movement rate:** bouts per minute of worn time, separate for angular rate and linear accel.
- **Vigor:** RMS and 95th percentile of `|ω|` (deg/s) and `|a_lin|` (g) inside bouts, plus the session RMS on all worn samples.
- **Time until the next movement:** mean and median still-bout length between movement bouts.
- **Static pose:** fraction of worn time spent in still bouts longer than 10 s and longer than 30 s.
- **Bookkeeping:** worn seconds, off-head seconds, whether the off-head time is a terminal suffix, never-worn flag, local start as 12-hour time (`8:55a`).
- **Within the session:** the same rate, vigor, and still-fraction on the first half vs second half of worn time, so a fade during one sitting is visible without a second pass over the XDF.

## Trends

New registered analysis `head_motion_trends`, same shape as [lateralization_trends.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\analysis\cross_session\analyses\lateralization_trends.py): calendar day, local hour (12-hour labels), weekday, and hours since a wake period (existing ≥5 h gap that covers 0:00–8:00). Never-worn sessions are omitted from the fits. Early vs late is a paired comparison on the half-session scalars.

Where `session_summary_v1` exists for the same path, add a second table of Spearman associations with `theta_rel`, `alpha_theta_ratio`, and `cog_aperiodic_exponent_mean`. Those are co-occurrence checks, not a tiredness label. The written caveat stays in the result: one person, no task or eyes-open marker, and stillness can be focused work as easily as fatigue.

Outputs: CSVs plus PNG summaries under the usual cross-session output dir. Times in tables use the 12-hour form.

## Code and how it is run

- [head_motion.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\analysis\cross_session\head_motion.py) — pure functions: quaternion rate, gravity removal, epoch labels, bout features. No file I/O.
- [head_motion_extract.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\analysis\cross_session\head_motion_extract.py) — one XDF in, one feature-store row out; skips rows whose params digest already matches; `gc` between files.
- [analyses/head_motion_trends.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\src\phoofflineeeganalysis\analysis\cross_session\analyses\head_motion_trends.py) — registered in `ensure_default_analyses`.
- [tests/cross_session/test_head_motion.py](c:\Users\pho\repos\EmotivEpoc\ACTIVE_DEV\PhoOfflineEEGAnalysis\tests\cross_session\test_head_motion.py) — constant quaternion plus 1 g gives ~0 deg/s and ~0 linear accel; a known rotation gives that rate; a CQ-zero flat-EEG suffix is excluded from vigor; a fully still no-EEG series is never-worn; a still series with real CQ and EEG stays worn.

After the tests pass, extract and run the cohort (PowerShell, from PhoOfflineEEGAnalysis):

```powershell
uv run python -m phoofflineeeganalysis.analysis.cross_session.head_motion_extract --start 2026-08-17 --end 2026-12-17
```

That command scores the on-disk sessions, writes `head_motion_v1`, then runs `head_motion_trends` for the same window and prints the never-worn list, the off-head suffixes, and the trend table.