"""Head-movement features from EPOC X quaternion/accel (or legacy gyro) samples.

Angular rate is the rotation angle between successive unit quaternions, in deg/s.
Linear acceleration is the accelerometer vector rotated into the world frame with
1 g removed from world-up. Headset-off epochs are a contact and EEG decision;
stillness alone stays in the worn movement stats.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

EPOCH_SEC = 2.0
EEG_ABSENT_STD_UV = 15.0
CQ_ON = 1.0
MIN_CONTACT_CHANNELS = 2
MIN_OFF_HEAD_RUN_SEC = 10.0
NEVER_WORN_FRACTION = 0.90
MIN_BOUT_SEC = 0.15
STILL_SEC = 10.0
STILL_LONG_SEC = 30.0
MAX_GAP_SEC = 0.5
MAX_HEAD_RATE_DPS = 720.0
MIN_NOISE_EPOCHS = 30
FALLBACK_ANG_DPS = 5.0
FALLBACK_ACC_G = 0.05
DESK_MEDIAN_ANG_DPS = 15.0
DESK_MEDIAN_LIN_G = 0.15
WORLD_UP = np.array([0.0, 0.0, 1.0], dtype=np.float64)

FEATURE_KEYS: Tuple[str, ...] = (
    "ang_bout_rate_per_min",
    "acc_bout_rate_per_min",
    "ang_rms_dps",
    "ang_p95_dps",
    "lin_acc_rms_g",
    "lin_acc_p95_g",
    "ang_bout_rms_dps",
    "ang_bout_p95_dps",
    "acc_bout_rms_g",
    "acc_bout_p95_g",
    "mean_still_sec",
    "median_still_sec",
    "static_frac_10s",
    "static_frac_30s",
    "worn_sec",
)


def series_cache_token() -> str:
    return f"ep{EPOCH_SEC:g}_eeg{EEG_ABSENT_STD_UV:g}_cq{CQ_ON:g}_mid{MIN_OFF_HEAD_RUN_SEC:g}_nw{NEVER_WORN_FRACTION:g}_gap{MAX_GAP_SEC:g}_cap{MAX_HEAD_RATE_DPS:g}_gyro0"


def scoring_params_digest(ang_threshold_dps: float, acc_threshold_g: float) -> str:
    return f"{series_cache_token()}_bout{MIN_BOUT_SEC:g}_ang{float(ang_threshold_dps):.4g}_acc{float(acc_threshold_g):.4g}"


def _as_2d(values: Optional[np.ndarray]) -> Optional[np.ndarray]:
    if values is None:
        return None
    arr = np.asarray(values, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr.reshape(-1, 1)
    return arr


def _finite_1d(values: np.ndarray) -> np.ndarray:
    arr = np.asarray(values, dtype=np.float64).reshape(-1)
    return arr[np.isfinite(arr)]


def _nanrms(values: np.ndarray) -> float:
    kept = _finite_1d(values)
    if kept.size == 0:
        return float("nan")
    return float(np.sqrt(np.mean(np.square(kept))))


def _nanquantile(values: np.ndarray, q: float) -> float:
    kept = _finite_1d(values)
    if kept.size == 0:
        return float("nan")
    return float(np.quantile(kept, q))


def quaternion_angular_rate_dps(quaternions: np.ndarray, timestamps: np.ndarray) -> np.ndarray:
    """Body rotation rate in deg/s. ``quaternions`` are ``(n, 4)`` as ``w, x, y, z``."""
    q = np.asarray(quaternions, dtype=np.float64)
    t = np.asarray(timestamps, dtype=np.float64).reshape(-1)
    out = np.full(t.shape[0], np.nan, dtype=np.float64)
    if q.ndim != 2 or q.shape[0] != t.shape[0] or q.shape[1] != 4 or t.shape[0] < 2:
        return out
    norms = np.linalg.norm(q, axis=1)
    good = np.isfinite(norms) & (norms > 1e-8)
    unit = np.zeros_like(q)
    unit[good] = q[good] / norms[good, None]
    dots = np.abs(np.sum(unit[1:] * unit[:-1], axis=1))
    dots = np.clip(dots, 0.0, 1.0)
    step_deg = np.degrees(2.0 * np.arccos(dots))
    dt = np.diff(t)
    valid = good[1:] & good[:-1] & np.isfinite(dt) & (dt > 0.0) & (dt <= MAX_GAP_SEC) & np.isfinite(step_deg)
    rate = np.full(dt.shape[0], np.nan, dtype=np.float64)
    rate[valid] = step_deg[valid] / dt[valid]
    out[1:] = rate
    out[out > MAX_HEAD_RATE_DPS] = np.nan
    return out


def gyro_angular_rate_dps(gyro: np.ndarray) -> np.ndarray:
    """Magnitude of a legacy gyro triple after removing each axis median, in deg/s.

    A constant bias (the September recordings sit near 120 deg/s with the head still)
    is subtracted before the norm. Samples above ``MAX_HEAD_RATE_DPS`` are dropped.
    """
    arr = np.asarray(gyro, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[1] < 3:
        return np.full(arr.shape[0] if arr.ndim >= 1 else 0, np.nan, dtype=np.float64)
    axes = arr[:, :3].copy()
    center = np.nanmedian(axes, axis=0)
    centered = axes - center
    rate = np.linalg.norm(centered, axis=1)
    rate[~np.all(np.isfinite(axes), axis=1)] = np.nan
    rate[rate > MAX_HEAD_RATE_DPS] = np.nan
    return rate


def _rotate_vectors(quaternions: np.ndarray, vectors: np.ndarray) -> np.ndarray:
    """Rotate ``vectors`` by unit quaternions ``(w, x, y, z)``."""
    w = quaternions[:, 0]
    xyz = quaternions[:, 1:4]
    t = 2.0 * np.cross(xyz, vectors)
    return vectors + (w[:, None] * t) + np.cross(xyz, t)


def linear_accel_magnitude_g(quaternions: np.ndarray, accel: np.ndarray) -> np.ndarray:
    """Magnitude of gravity-removed acceleration in g. Identity quaternion treats +Z as up."""
    q = np.asarray(quaternions, dtype=np.float64)
    a = np.asarray(accel, dtype=np.float64)
    out = np.full(a.shape[0] if a.ndim == 2 else 0, np.nan, dtype=np.float64)
    if q.ndim != 2 or a.ndim != 2 or q.shape[0] != a.shape[0] or q.shape[1] != 4 or a.shape[1] < 3:
        return out
    norms = np.linalg.norm(q, axis=1)
    good = np.isfinite(norms) & (norms > 1e-8) & np.all(np.isfinite(a[:, :3]), axis=1)
    unit = np.zeros_like(q)
    unit[good] = q[good] / norms[good, None]
    world = np.full_like(a[:, :3], np.nan)
    if np.any(good):
        world[good] = _rotate_vectors(unit[good], a[good, :3])
    linear = world - WORLD_UP
    mag = np.linalg.norm(linear, axis=1)
    out[good] = mag[good]
    return out


def accel_magnitude_deviation_g(accel: np.ndarray) -> np.ndarray:
    """``||a| - 1|`` in g. Independent of which axis is up."""
    a = np.asarray(accel, dtype=np.float64)
    if a.ndim != 2 or a.shape[1] < 3:
        return np.full(a.shape[0] if a.ndim >= 1 else 0, np.nan, dtype=np.float64)
    mag = np.linalg.norm(a[:, :3], axis=1)
    out = np.abs(mag - 1.0)
    out[~np.all(np.isfinite(a[:, :3]), axis=1)] = np.nan
    return out


def sample_durations(timestamps: np.ndarray) -> np.ndarray:
    """Seconds represented by each sample. Gaps longer than ``MAX_GAP_SEC`` do not inflate the sample."""
    t = np.asarray(timestamps, dtype=np.float64).reshape(-1)
    out = np.zeros(t.shape[0], dtype=np.float64)
    if t.shape[0] == 0:
        return out
    if t.shape[0] == 1:
        return out
    dt = np.diff(t)
    positive = dt[np.isfinite(dt) & (dt > 0.0)]
    med = float(np.median(positive)) if positive.size else 0.0
    step = np.where(np.isfinite(dt) & (dt > 0.0) & (dt <= MAX_GAP_SEC), dt, med)
    out[:-1] = step
    out[-1] = med
    return out


def _epoch_edges(t0: float, t1: float, epoch_sec: float) -> np.ndarray:
    if not np.isfinite(t0) or not np.isfinite(t1) or t1 <= t0 or epoch_sec <= 0.0:
        return np.zeros(0, dtype=np.float64)
    n_epochs = int(np.ceil((t1 - t0) / float(epoch_sec)))
    edges = t0 + np.arange(n_epochs + 1, dtype=np.float64) * float(epoch_sec)
    edges[-1] = t1
    return edges


def _slice_bounds(times: np.ndarray, t0: float, t1: float) -> Tuple[int, int]:
    if times.size == 0:
        return 0, 0
    i0 = int(np.searchsorted(times, t0, side="left"))
    i1 = int(np.searchsorted(times, t1, side="left"))
    return i0, max(i0, i1)


def _channel_contact_and_eeg(cq_block: Optional[np.ndarray], eeg_block: Optional[np.ndarray]) -> Tuple[int, float, float]:
    n_contact = 0
    median_cq = float("nan")
    if cq_block is not None and cq_block.size and cq_block.shape[0] > 0:
        channel_median = np.nanmedian(cq_block, axis=0)
        finite = channel_median[np.isfinite(channel_median)]
        n_contact = int(np.count_nonzero(finite >= CQ_ON))
        median_cq = float(np.nanmedian(finite)) if finite.size else float("nan")
    eeg_std = float("nan")
    if eeg_block is not None and eeg_block.shape[0] >= 4:
        centered = eeg_block - np.nanmean(eeg_block, axis=0, keepdims=True)
        channel_std = np.nanstd(centered, axis=0)
        finite_std = channel_std[np.isfinite(channel_std)]
        if finite_std.size:
            eeg_std = float(np.median(finite_std))
    return n_contact, median_cq, eeg_std


def label_off_head_epochs(off_candidate: np.ndarray, edges: np.ndarray, *, min_mid_sec: float = MIN_OFF_HEAD_RUN_SEC) -> np.ndarray:
    """Keep a candidate run when it reaches the last epoch, or when it lasts at least ``min_mid_sec``."""
    candidate = np.asarray(off_candidate, dtype=bool).reshape(-1)
    off = np.zeros(candidate.shape[0], dtype=bool)
    if candidate.size == 0 or edges.shape[0] != candidate.shape[0] + 1:
        return off
    i = 0
    n = int(candidate.shape[0])
    while i < n:
        if not candidate[i]:
            i += 1
            continue
        j = i + 1
        while j < n and candidate[j]:
            j += 1
        ## END while j < n and candidate[j]...

        duration = float(edges[j] - edges[i])
        if j == n or duration + 1e-9 >= float(min_mid_sec):
            off[i:j] = True
        i = j
    ## END while i < n...

    return off


def build_epoch_table(motion_t: np.ndarray, ang_dps: np.ndarray, lin_g: np.ndarray, acc_dev: np.ndarray, *, eeg_t: Optional[np.ndarray] = None, eeg: Optional[np.ndarray] = None, cq_t: Optional[np.ndarray] = None, cq: Optional[np.ndarray] = None, epoch_sec: float = EPOCH_SEC, eeg_absent_std_uv: float = EEG_ABSENT_STD_UV, min_contact: int = MIN_CONTACT_CHANNELS) -> Dict[str, np.ndarray]:
    """Per-epoch contact, EEG std, motion RMS, and the off-head label."""
    t = np.asarray(motion_t, dtype=np.float64).reshape(-1)
    empty = {
        "edges": np.zeros(0, dtype=np.float64),
        "ang_rms": np.zeros(0, dtype=np.float64),
        "lin_rms": np.zeros(0, dtype=np.float64),
        "acc_dev_rms": np.zeros(0, dtype=np.float64),
        "n_contact": np.zeros(0, dtype=np.int32),
        "median_cq": np.zeros(0, dtype=np.float64),
        "eeg_std": np.zeros(0, dtype=np.float64),
        "off_head": np.zeros(0, dtype=bool),
    }
    if t.size < 2:
        return empty
    edges = _epoch_edges(float(t[0]), float(t[-1]), float(epoch_sec))
    n_epochs = int(edges.size - 1)
    if n_epochs <= 0:
        return empty
    eeg_times = np.asarray(eeg_t, dtype=np.float64).reshape(-1) if eeg_t is not None else np.zeros(0, dtype=np.float64)
    cq_times = np.asarray(cq_t, dtype=np.float64).reshape(-1) if cq_t is not None else np.zeros(0, dtype=np.float64)
    eeg_arr = _as_2d(eeg)
    cq_arr = _as_2d(cq)
    ang = np.asarray(ang_dps, dtype=np.float64).reshape(-1)
    lin = np.asarray(lin_g, dtype=np.float64).reshape(-1)
    dev = np.asarray(acc_dev, dtype=np.float64).reshape(-1)
    ang_rms = np.full(n_epochs, np.nan, dtype=np.float64)
    lin_rms = np.full(n_epochs, np.nan, dtype=np.float64)
    dev_rms = np.full(n_epochs, np.nan, dtype=np.float64)
    n_contact = np.zeros(n_epochs, dtype=np.int32)
    median_cq = np.full(n_epochs, np.nan, dtype=np.float64)
    eeg_std = np.full(n_epochs, np.nan, dtype=np.float64)
    candidate = np.zeros(n_epochs, dtype=bool)
    populated = np.zeros(n_epochs, dtype=bool)
    for index in range(n_epochs):
        t0 = float(edges[index])
        t1 = float(edges[index + 1])
        m0, m1 = _slice_bounds(t, t0, t1)
        if index == n_epochs - 1:
            m1 = max(m1, int(t.shape[0]))
        populated[index] = m1 > m0
        ang_rms[index] = _nanrms(ang[m0:m1])
        lin_rms[index] = _nanrms(lin[m0:m1])
        dev_rms[index] = _nanrms(dev[m0:m1])
        e0, e1 = _slice_bounds(eeg_times, t0, t1)
        c0, c1 = _slice_bounds(cq_times, t0, t1)
        eeg_block = eeg_arr[e0:e1] if eeg_arr is not None and eeg_times.size else None
        cq_block = cq_arr[c0:c1] if cq_arr is not None and cq_times.size else None
        n_contact[index], median_cq[index], eeg_std[index] = _channel_contact_and_eeg(cq_block, eeg_block)
        eeg_absent = (not np.isfinite(eeg_std[index])) or (float(eeg_std[index]) <= float(eeg_absent_std_uv))
        candidate[index] = bool(populated[index]) and (int(n_contact[index]) < int(min_contact)) and eeg_absent
    ## END for index in range(n_epochs)...

    off = label_off_head_epochs(candidate, edges)
    return {
        "edges": edges,
        "ang_rms": ang_rms,
        "lin_rms": lin_rms,
        "acc_dev_rms": dev_rms,
        "n_contact": n_contact,
        "median_cq": median_cq,
        "eeg_std": eeg_std,
        "off_head": off,
        "populated": populated,
    }


def worn_mask_from_epochs(motion_t: np.ndarray, edges: np.ndarray, off_head: np.ndarray) -> np.ndarray:
    t = np.asarray(motion_t, dtype=np.float64).reshape(-1)
    worn = np.zeros(t.shape[0], dtype=bool)
    if t.size == 0 or edges.size < 2 or off_head.size != edges.size - 1:
        return worn
    index = np.searchsorted(edges, t, side="right") - 1
    valid = (index >= 0) & (index < off_head.size) & (t >= edges[0]) & (t <= edges[-1])
    # The last timestamp equals the final edge and would otherwise fall past the last bin.
    on_end = t == edges[-1]
    index = np.where(on_end, off_head.size - 1, index)
    valid = valid | on_end
    worn[valid] = ~off_head[index[valid]]
    return worn


def _true_runs(mask: np.ndarray, timestamps: np.ndarray) -> List[Tuple[int, int]]:
    """Inclusive-exclusive runs of True, split when the time gap exceeds ``MAX_GAP_SEC``."""
    flag = np.asarray(mask, dtype=bool).reshape(-1)
    t = np.asarray(timestamps, dtype=np.float64).reshape(-1)
    runs: List[Tuple[int, int]] = []
    n = int(flag.shape[0])
    i = 0
    while i < n:
        if not flag[i] or not np.isfinite(t[i]):
            i += 1
            continue
        j = i + 1
        while j < n and flag[j] and np.isfinite(t[j]) and (t[j] - t[j - 1]) <= MAX_GAP_SEC:
            j += 1
        ## END while j < n and flag[j]...

        runs.append((i, j))
        i = j
    ## END while i < n...

    return runs


def movement_bout_mask(active: np.ndarray, timestamps: np.ndarray, durations: np.ndarray, *, min_sec: float = MIN_BOUT_SEC) -> np.ndarray:
    keep = np.zeros(np.asarray(active).shape[0], dtype=bool)
    for i0, i1 in _true_runs(active, timestamps):
        if float(np.sum(durations[i0:i1])) + 1e-9 >= float(min_sec):
            keep[i0:i1] = True
    ## END for i0, i1 in _true_runs(active, timestamps)...

    return keep


def _bout_durations(mask: np.ndarray, timestamps: np.ndarray, durations: np.ndarray) -> np.ndarray:
    spans: List[float] = []
    for i0, i1 in _true_runs(mask, timestamps):
        spans.append(float(np.sum(durations[i0:i1])))
    ## END for i0, i1 in _true_runs(mask, timestamps)...

    if not spans:
        return np.zeros(0, dtype=np.float64)
    return np.asarray(spans, dtype=np.float64)


def _feature_block(ang: np.ndarray, lin: np.ndarray, worn: np.ndarray, timestamps: np.ndarray, durations: np.ndarray, *, ang_threshold_dps: float, acc_threshold_g: float) -> Dict[str, float]:
    worn_sec = float(np.sum(durations[worn])) if worn.size else 0.0
    ang_active = worn & np.isfinite(ang) & (ang > float(ang_threshold_dps))
    acc_active = worn & np.isfinite(lin) & (lin > float(acc_threshold_g))
    ang_bouts = movement_bout_mask(ang_active, timestamps, durations)
    acc_bouts = movement_bout_mask(acc_active, timestamps, durations)
    moving = ang_bouts | acc_bouts
    still = worn & ~moving
    still_durs = _bout_durations(still, timestamps, durations)
    minutes = worn_sec / 60.0 if worn_sec > 0.0 else float("nan")
    n_ang = len(_true_runs(ang_bouts, timestamps))
    n_acc = len(_true_runs(acc_bouts, timestamps))
    long_10 = float(np.sum(still_durs[still_durs >= STILL_SEC])) if still_durs.size else 0.0
    long_30 = float(np.sum(still_durs[still_durs >= STILL_LONG_SEC])) if still_durs.size else 0.0
    return {
        "worn_sec": worn_sec,
        "ang_bout_rate_per_min": float(n_ang / minutes) if np.isfinite(minutes) and minutes > 0.0 else float("nan"),
        "acc_bout_rate_per_min": float(n_acc / minutes) if np.isfinite(minutes) and minutes > 0.0 else float("nan"),
        "ang_rms_dps": _nanrms(ang[worn]),
        "ang_p95_dps": _nanquantile(ang[worn], 0.95),
        "lin_acc_rms_g": _nanrms(lin[worn]),
        "lin_acc_p95_g": _nanquantile(lin[worn], 0.95),
        "ang_bout_rms_dps": _nanrms(ang[ang_bouts]),
        "ang_bout_p95_dps": _nanquantile(ang[ang_bouts], 0.95),
        "acc_bout_rms_g": _nanrms(lin[acc_bouts]),
        "acc_bout_p95_g": _nanquantile(lin[acc_bouts], 0.95),
        "mean_still_sec": float(np.mean(still_durs)) if still_durs.size else float("nan"),
        "median_still_sec": float(np.median(still_durs)) if still_durs.size else float("nan"),
        "static_frac_10s": float(long_10 / worn_sec) if worn_sec > 0.0 else float("nan"),
        "static_frac_30s": float(long_30 / worn_sec) if worn_sec > 0.0 else float("nan"),
    }


def _prefix_block(prefix: str, block: Dict[str, float], keys: Sequence[str]) -> Dict[str, float]:
    return {f"{prefix}{key}": float(block[key]) for key in keys}


def off_head_epoch_medians(motion_t: np.ndarray, values: np.ndarray, epoch_t0: np.ndarray, epoch_t1: np.ndarray, epoch_off: np.ndarray) -> np.ndarray:
    """Median of finite samples in each off-head epoch. A few glitch samples do not set the level."""
    t = np.asarray(motion_t, dtype=np.float64).reshape(-1)
    vals = np.asarray(values, dtype=np.float64).reshape(-1)
    t0 = np.asarray(epoch_t0, dtype=np.float64).reshape(-1)
    t1 = np.asarray(epoch_t1, dtype=np.float64).reshape(-1)
    off = np.asarray(epoch_off, dtype=bool).reshape(-1)
    n = int(min(t0.size, t1.size, off.size))
    levels: List[float] = []
    for index in range(n):
        if not bool(off[index]):
            continue
        if index == n - 1:
            chosen = vals[(t >= float(t0[index])) & (t <= float(t1[index]))]
        else:
            chosen = vals[(t >= float(t0[index])) & (t < float(t1[index]))]
        finite = chosen[np.isfinite(chosen)]
        if finite.size:
            levels.append(float(np.median(finite)))
    ## END for index in range(n)...

    return np.asarray(levels, dtype=np.float64)


def noise_floor_thresholds(epoch_ang_rms: np.ndarray, epoch_lin_rms: np.ndarray, *, min_epochs: int = MIN_NOISE_EPOCHS) -> Dict[str, Any]:
    """99th percentile of never-worn epoch RMS values, or a fixed floor when that set is too small."""
    ang = _finite_1d(np.asarray(epoch_ang_rms, dtype=np.float64))
    lin = _finite_1d(np.asarray(epoch_lin_rms, dtype=np.float64))
    n_epochs = int(min(ang.size, lin.size))
    if ang.size < int(min_epochs) or lin.size < int(min_epochs):
        return {"ang_threshold_dps": float(FALLBACK_ANG_DPS), "acc_threshold_g": float(FALLBACK_ACC_G), "source": "fallback", "n_epochs": n_epochs}
    return {
        "ang_threshold_dps": float(np.quantile(ang, 0.99)),
        "acc_threshold_g": float(np.quantile(lin, 0.99)),
        "source": "never_worn_p99",
        "n_epochs": n_epochs,
    }


def desk_epoch_is_still(epoch_ang_rms: np.ndarray, epoch_lin_rms: np.ndarray, *, max_median_ang_dps: float = DESK_MEDIAN_ANG_DPS, max_median_lin_g: float = DESK_MEDIAN_LIN_G) -> bool:
    """False when a never-worn file was waved around rather than sitting still."""
    ang = _finite_1d(np.asarray(epoch_ang_rms, dtype=np.float64))
    lin = _finite_1d(np.asarray(epoch_lin_rms, dtype=np.float64))
    if ang.size == 0 or lin.size == 0:
        return False
    return bool(float(np.median(ang)) <= float(max_median_ang_dps) and float(np.median(lin)) <= float(max_median_lin_g))


def bout_intervals(motion_t: np.ndarray, ang_dps: np.ndarray, lin_g: np.ndarray, worn: np.ndarray, *, ang_threshold_dps: float, acc_threshold_g: float) -> Dict[str, np.ndarray]:
    """Worn bouts as arrays. ``bout_kind`` is 1 angular, 2 linear-accel, 3 still."""
    t = np.asarray(motion_t, dtype=np.float64).reshape(-1)
    ang = np.asarray(ang_dps, dtype=np.float64).reshape(-1)
    lin = np.asarray(lin_g, dtype=np.float64).reshape(-1)
    mask = np.asarray(worn, dtype=bool).reshape(-1)
    durations = sample_durations(t)
    ang_bouts = movement_bout_mask(mask & np.isfinite(ang) & (ang > float(ang_threshold_dps)), t, durations)
    acc_bouts = movement_bout_mask(mask & np.isfinite(lin) & (lin > float(acc_threshold_g)), t, durations)
    still = mask & ~(ang_bouts | acc_bouts)
    rows: List[Tuple[float, float, int, float]] = []
    for bout_mask, kind in ((ang_bouts, 1), (acc_bouts, 2), (still, 3)):
        for i0, i1 in _true_runs(bout_mask, t):
            rows.append((float(t[i0]), float(t[i1 - 1]), int(kind), float(np.sum(durations[i0:i1]))))
        ## END for i0, i1 in _true_runs(bout_mask, t)...
    ## END for bout_mask, kind in ((ang_bouts, 1), (acc_bouts, 2), (still, 3))...

    if not rows:
        return {"bout_t0": np.zeros(0, dtype=np.float64), "bout_t1": np.zeros(0, dtype=np.float64), "bout_kind": np.zeros(0, dtype=np.int8), "bout_duration_s": np.zeros(0, dtype=np.float64)}
    packed = np.asarray(rows, dtype=np.float64)
    return {"bout_t0": packed[:, 0], "bout_t1": packed[:, 1], "bout_kind": packed[:, 2].astype(np.int8), "bout_duration_s": packed[:, 3]}


def features_from_series(motion_t: np.ndarray, ang_dps: np.ndarray, lin_g: np.ndarray, worn: np.ndarray, *, ang_threshold_dps: float, acc_threshold_g: float) -> Dict[str, float]:
    """Bout rate, vigor, and stillness on worn samples, plus the same block on each half of worn time."""
    t = np.asarray(motion_t, dtype=np.float64).reshape(-1)
    ang = np.asarray(ang_dps, dtype=np.float64).reshape(-1)
    lin = np.asarray(lin_g, dtype=np.float64).reshape(-1)
    mask = np.asarray(worn, dtype=bool).reshape(-1)
    durations = sample_durations(t)
    full = _feature_block(ang, lin, mask, t, durations, ang_threshold_dps=ang_threshold_dps, acc_threshold_g=acc_threshold_g)
    half_keys = (
        "ang_bout_rate_per_min",
        "acc_bout_rate_per_min",
        "ang_rms_dps",
        "lin_acc_rms_g",
        "mean_still_sec",
        "static_frac_10s",
        "worn_sec",
    )
    early_mask = np.zeros(mask.shape[0], dtype=bool)
    late_mask = np.zeros(mask.shape[0], dtype=bool)
    worn_index = np.flatnonzero(mask)
    if worn_index.size >= 2:
        mid = int(worn_index.size // 2)
        early_mask[worn_index[:mid]] = True
        late_mask[worn_index[mid:]] = True
    early = _feature_block(ang, lin, early_mask, t, durations, ang_threshold_dps=ang_threshold_dps, acc_threshold_g=acc_threshold_g)
    late = _feature_block(ang, lin, late_mask, t, durations, ang_threshold_dps=ang_threshold_dps, acc_threshold_g=acc_threshold_g)
    out = dict(full)
    out.update(_prefix_block("early_", early, half_keys))
    out.update(_prefix_block("late_", late, half_keys))
    return out


def _terminal_and_mid_seconds(edges: np.ndarray, off_head: np.ndarray) -> Tuple[float, float]:
    if off_head.size == 0:
        return 0.0, 0.0
    widths = np.diff(edges)
    total = float(np.sum(widths[off_head]))
    terminal = 0.0
    if bool(off_head[-1]):
        i = int(off_head.size)
        while i > 0 and bool(off_head[i - 1]):
            i -= 1
        ## END while i > 0 and bool(off_head[i - 1])...

        terminal = float(np.sum(widths[i:]))
    return terminal, float(max(0.0, total - terminal))


def prepare_motion_series(motion_t: np.ndarray, accel: np.ndarray, *, quaternions: Optional[np.ndarray] = None, gyro: Optional[np.ndarray] = None, eeg_t: Optional[np.ndarray] = None, eeg: Optional[np.ndarray] = None, cq_t: Optional[np.ndarray] = None, cq: Optional[np.ndarray] = None, epoch_sec: float = EPOCH_SEC, eeg_absent_std_uv: float = EEG_ABSENT_STD_UV) -> Dict[str, Any]:
    """Angular rate, linear accel, worn mask, and epoch table. Movement thresholds are not applied yet."""
    t = np.asarray(motion_t, dtype=np.float64).reshape(-1)
    acc = np.asarray(accel, dtype=np.float64)
    if gyro is not None:
        ang = gyro_angular_rate_dps(gyro)
        motion_kind = "gyro"
    elif quaternions is not None:
        ang = quaternion_angular_rate_dps(quaternions, t)
        motion_kind = "quaternion"
    else:
        ang = np.full(t.shape[0], np.nan, dtype=np.float64)
        motion_kind = "none"
    if quaternions is not None:
        lin = linear_accel_magnitude_g(quaternions, acc)
    else:
        lin = accel_magnitude_deviation_g(acc)
    dev = accel_magnitude_deviation_g(acc)
    epochs = build_epoch_table(t, ang, lin, dev, eeg_t=eeg_t, eeg=eeg, cq_t=cq_t, cq=cq, epoch_sec=epoch_sec, eeg_absent_std_uv=eeg_absent_std_uv)
    worn = worn_mask_from_epochs(t, epochs["edges"], epochs["off_head"])
    off = epochs["off_head"]
    populated = np.asarray(epochs.get("populated", np.ones(off.shape[0], dtype=bool)), dtype=bool)
    if populated.shape[0] != off.shape[0]:
        populated = np.ones(off.shape[0], dtype=bool)
    n_epochs = int(np.count_nonzero(populated)) if populated.size else 0
    off_fraction = float(np.mean(off[populated])) if n_epochs else float("nan")
    never = bool(n_epochs > 0 and off_fraction + 1e-9 >= NEVER_WORN_FRACTION)
    terminal_sec, mid_sec = _terminal_and_mid_seconds(epochs["edges"], off)
    durations = sample_durations(t)
    return {
        "motion_t": t,
        "ang_dps": ang,
        "lin_g": lin,
        "acc_dev": dev,
        "worn": worn,
        "epochs": epochs,
        "motion_kind": motion_kind,
        "never_worn": int(never),
        "n_epochs": n_epochs,
        "off_head_fraction": off_fraction,
        "worn_sec": float(np.sum(durations[worn])) if worn.size else 0.0,
        "off_head_sec": float(terminal_sec + mid_sec),
        "terminal_off_sec": float(terminal_sec),
        "mid_off_sec": float(mid_sec),
        "median_cq": float(np.nanmedian(epochs["median_cq"])) if n_epochs else float("nan"),
        "median_eeg_std_uv": float(np.nanmedian(epochs["eeg_std"])) if n_epochs else float("nan"),
        "duration_s": float(t[-1] - t[0]) if t.size >= 2 else 0.0,
    }


def score_head_motion(motion_t: np.ndarray, quaternions: Optional[np.ndarray], accel: np.ndarray, *, gyro: Optional[np.ndarray] = None, eeg_t: Optional[np.ndarray] = None, eeg: Optional[np.ndarray] = None, cq_t: Optional[np.ndarray] = None, cq: Optional[np.ndarray] = None, ang_threshold_dps: float = FALLBACK_ANG_DPS, acc_threshold_g: float = FALLBACK_ACC_G, epoch_sec: float = EPOCH_SEC, eeg_absent_std_uv: float = EEG_ABSENT_STD_UV) -> Dict[str, Any]:
    """Off-head bookkeeping plus movement features at the given bout thresholds."""
    prepared = prepare_motion_series(motion_t, accel, quaternions=quaternions, gyro=gyro, eeg_t=eeg_t, eeg=eeg, cq_t=cq_t, cq=cq, epoch_sec=epoch_sec, eeg_absent_std_uv=eeg_absent_std_uv)
    features = features_from_series(prepared["motion_t"], prepared["ang_dps"], prepared["lin_g"], prepared["worn"], ang_threshold_dps=ang_threshold_dps, acc_threshold_g=acc_threshold_g)
    epochs = prepared["epochs"]
    off = epochs["off_head"]
    row: Dict[str, Any] = {
        "motion_kind": prepared["motion_kind"],
        "never_worn": prepared["never_worn"],
        "n_epochs": prepared["n_epochs"],
        "off_head_fraction": prepared["off_head_fraction"],
        "off_head_sec": prepared["off_head_sec"],
        "terminal_off_sec": prepared["terminal_off_sec"],
        "mid_off_sec": prepared["mid_off_sec"],
        "median_cq": prepared["median_cq"],
        "median_eeg_std_uv": prepared["median_eeg_std_uv"],
        "duration_s": prepared["duration_s"],
        "ang_threshold_dps": float(ang_threshold_dps),
        "acc_threshold_g": float(acc_threshold_g),
        "epoch_ang_rms_p50": _nanquantile(epochs["ang_rms"][off], 0.50) if np.any(off) else _nanquantile(epochs["ang_rms"], 0.50),
        "epoch_ang_rms_p99": _nanquantile(epochs["ang_rms"][off], 0.99) if np.any(off) else _nanquantile(epochs["ang_rms"], 0.99),
        "epoch_lin_rms_p50": _nanquantile(epochs["lin_rms"][off], 0.50) if np.any(off) else _nanquantile(epochs["lin_rms"], 0.50),
        "epoch_lin_rms_p99": _nanquantile(epochs["lin_rms"][off], 0.99) if np.any(off) else _nanquantile(epochs["lin_rms"], 0.99),
    }
    row.update(features)
    return row


__all__ = [
    "EPOCH_SEC",
    "EEG_ABSENT_STD_UV",
    "FALLBACK_ACC_G",
    "FALLBACK_ANG_DPS",
    "FEATURE_KEYS",
    "accel_magnitude_deviation_g",
    "bout_intervals",
    "build_epoch_table",
    "desk_epoch_is_still",
    "features_from_series",
    "gyro_angular_rate_dps",
    "linear_accel_magnitude_g",
    "noise_floor_thresholds",
    "prepare_motion_series",
    "quaternion_angular_rate_dps",
    "score_head_motion",
    "scoring_params_digest",
    "series_cache_token",
]
