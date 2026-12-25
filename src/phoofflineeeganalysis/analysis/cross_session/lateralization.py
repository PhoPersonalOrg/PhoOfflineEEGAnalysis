"""Homologous-pair EEG laterality with per-epoch contact-quality gating.

Session score for a pair is ln(mean right-band power) - ln(mean left-band power)
over epochs where both electrodes pass contact quality, amplitude, and motion gates.
Power is averaged first and only then log-transformed (Smith, Reznik, Stewart, and Allen, 2017).
A missing side of a pair is left missing. It is not interpolated.
"""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

import numpy as np

HOMOLOGOUS_PAIRS: Tuple[Tuple[str, str, str], ...] = (
    ("F3", "F4", "frontal_f3f4"),
    ("AF3", "AF4", "frontal_af3af4"),
    ("F7", "F8", "frontal_f7f8"),
    ("FC5", "FC6", "frontocentral_fc5fc6"),
    ("T7", "T8", "temporal_t7t8"),
    ("P7", "P8", "parietal_p7p8"),
    ("O1", "O2", "occipital_o1o2"),
)

PRIMARY_PAIR_ID = "frontal_f3f4"

EPOCH_SEC = 2.0
MIN_CQ = 2.0
MIN_CQ_FRACTION = 0.80
MIN_VALID_EPOCHS = 30
FLAT_STD_UV = 0.5
OUTLIER_ABS_UV = 200.0
MOTION_BAD_FRACTION = 0.20
UV_SCALE_STD_THRESHOLD = 0.05

BANDS: Dict[str, Tuple[float, float]] = {
    "theta": (4.0, 8.0),
    "alpha": (8.0, 13.0),
    "beta": (13.0, 30.0),
}
LATERALITY_BANDS: Tuple[str, ...] = ("alpha", "theta", "beta")

PAIR_FIELDS: Tuple[str, ...] = (
    "alpha_ln",
    "theta_ln",
    "beta_ln",
    "n_valid_epochs",
    "n_epochs",
    "valid_fraction",
    "cq_left",
    "cq_right",
    "cq_imbalance",
    "min_cq",
    "log_total_alpha",
    "alpha_early",
    "alpha_late",
    "cq_imbalance_early",
    "cq_imbalance_late",
    "min_cq_early",
    "min_cq_late",
    "log_total_alpha_early",
    "log_total_alpha_late",
    "n_valid_early",
    "n_valid_late",
)


def pair_column(pair_id: str, field: str) -> str:
    return f"{pair_id}_{field}"


def scoring_params_digest() -> str:
    return f"ep{EPOCH_SEC:g}_cq{MIN_CQ:g}_frac{MIN_CQ_FRACTION:g}_min{MIN_VALID_EPOCHS}_flat{FLAT_STD_UV:g}_abs{OUTLIER_ABS_UV:g}_mot{MOTION_BAD_FRACTION:g}"


def samples_to_microvolts(values: np.ndarray) -> Tuple[np.ndarray, str]:
    """Return ``(values_in_uV, unit_tag)``. Volt-scale EEG (median channel std < 0.05) is multiplied by 1e6."""
    arr = np.asarray(values, dtype=np.float64)
    if arr.size == 0 or not np.any(np.isfinite(arr)):
        return arr, "empty"
    if arr.ndim == 1:
        med = float(np.nanstd(arr))
    else:
        med = float(np.nanmedian(np.nanstd(arr, axis=-1)))
    if np.isfinite(med) and med < UV_SCALE_STD_THRESHOLD:
        return arr * 1e6, "volts_to_uv"
    return arr, "uv"


def step_hold_align(source_t: np.ndarray, source_values: np.ndarray, target_t: np.ndarray) -> np.ndarray:
    """Last-observation-carried-forward onto ``target_t``. Samples before the first source time are NaN.

    Same lookup as ``compute_quality_masked_eeg``: ``searchsorted(..., side='right') - 1``.
    ``source_values`` is shape ``(n_source,)`` or ``(n_source, n_channels)``.
    """
    src_t = np.asarray(source_t, dtype=np.float64).reshape(-1)
    tgt_t = np.asarray(target_t, dtype=np.float64).reshape(-1)
    vals = np.asarray(source_values, dtype=np.float64)
    single = vals.ndim == 1
    if single:
        vals = vals.reshape(-1, 1)
    if vals.shape[0] != src_t.shape[0]:
        raise ValueError(f"step_hold_align: source_t length {src_t.shape[0]} != values length {vals.shape[0]}")
    n_tgt = int(tgt_t.shape[0])
    n_ch = int(vals.shape[1])
    out = np.full((n_tgt, n_ch), np.nan, dtype=np.float64)
    finite_t = np.isfinite(src_t)
    if not np.any(finite_t):
        return out[:, 0] if single else out
    if not np.all(finite_t):
        src_t = src_t[finite_t]
        vals = vals[finite_t]
    if src_t.shape[0] > 1 and np.any(np.diff(src_t) <= 0.0):
        order = np.argsort(src_t, kind="mergesort")
        src_t = src_t[order]
        vals = vals[order]
    if src_t.shape[0] > 1 and np.any(np.diff(src_t) <= 0.0):
        keep = np.empty(src_t.shape[0], dtype=bool)
        keep[:-1] = src_t[:-1] != src_t[1:]
        keep[-1] = True
        src_t = src_t[keep]
        vals = vals[keep]
    idx = np.searchsorted(src_t, tgt_t, side="right") - 1
    valid = idx >= 0
    if np.any(valid):
        out[valid, :] = vals[idx[valid], :]
    return out[:, 0] if single else out


def _periodogram_density(epochs: np.ndarray, sfreq: float) -> Tuple[np.ndarray, np.ndarray]:
    """One-segment Hann periodogram, PSD density, shape ``(n_epochs, n_freqs)``."""
    n_ep, epoch_len = epochs.shape
    means = np.nanmean(epochs, axis=1, keepdims=True)
    filled = np.where(np.isfinite(epochs), epochs, means)
    filled = np.where(np.isfinite(filled), filled, 0.0)
    filled = filled - np.mean(filled, axis=1, keepdims=True)
    window = np.hanning(epoch_len)
    spec = np.fft.rfft(filled * window, axis=1)
    scale = float(sfreq) * float(np.sum(window ** 2))
    psd = (np.abs(spec) ** 2) / scale
    if psd.shape[1] > 2:
        psd[:, 1:-1] *= 2.0
    elif psd.shape[1] == 2:
        psd[:, 1] *= 2.0
    freqs = np.fft.rfftfreq(epoch_len, d=1.0 / float(sfreq))
    return freqs, psd


def _band_power(freqs: np.ndarray, psd: np.ndarray, band: Tuple[float, float]) -> np.ndarray:
    lo, hi = band
    mask = (freqs >= lo) & (freqs < hi)
    if int(np.count_nonzero(mask)) >= 2:
        return np.trapezoid(psd[:, mask], freqs[mask], axis=1)
    if not np.any(mask):
        return np.full(psd.shape[0], np.nan, dtype=np.float64)
    return np.mean(psd[:, mask], axis=1) * float(hi - lo)


def _ln_diff(power_right: np.ndarray, power_left: np.ndarray) -> float:
    right = np.asarray(power_right, dtype=np.float64).reshape(-1)
    left = np.asarray(power_left, dtype=np.float64).reshape(-1)
    both = np.isfinite(right) & np.isfinite(left) & (right > 0.0) & (left > 0.0)
    if not np.any(both):
        return float("nan")
    mean_r = float(np.mean(right[both]))
    mean_l = float(np.mean(left[both]))
    if mean_r <= 0.0 or mean_l <= 0.0:
        return float("nan")
    return float(np.log(mean_r) - np.log(mean_l))


def _log_mean_alpha(power_right: np.ndarray, power_left: np.ndarray) -> float:
    right = np.asarray(power_right, dtype=np.float64).reshape(-1)
    left = np.asarray(power_left, dtype=np.float64).reshape(-1)
    both = np.isfinite(right) & np.isfinite(left)
    if not np.any(both):
        return float("nan")
    level = float(np.mean((right[both] + left[both]) / 2.0))
    if not np.isfinite(level) or level <= 0.0:
        return float("nan")
    return float(np.log(level))


def _epoch_channel_ok(sig: np.ndarray, cq: np.ndarray, *, min_cq: float, min_cq_fraction: float, flat_std_uv: float, outlier_abs_uv: float) -> np.ndarray:
    cq_ep = cq.reshape(sig.shape)
    sig_ok_frac = np.mean(np.isfinite(sig), axis=1)
    good_cq = np.isfinite(cq_ep) & (cq_ep >= float(min_cq))
    cq_frac = np.mean(good_cq, axis=1)
    with np.errstate(invalid="ignore"):
        center = np.nanmean(sig, axis=1, keepdims=True)
        centered = np.where(np.isfinite(sig), sig - center, np.nan)
        std = np.nanstd(centered, axis=1)
        peak = np.nanmax(np.abs(centered), axis=1)
    return (sig_ok_frac >= float(min_cq_fraction)) & (cq_frac >= float(min_cq_fraction)) & (std >= float(flat_std_uv)) & (peak <= float(outlier_abs_uv)) & np.isfinite(std) & np.isfinite(peak)


def _half_summary(valid: np.ndarray, early: np.ndarray, power_r: np.ndarray, power_l: np.ndarray, cq_r: np.ndarray, cq_l: np.ndarray, *, half_min: int) -> Dict[str, float]:
    empty = {"alpha_ln": float("nan"), "cq_imbalance": float("nan"), "min_cq": float("nan"), "log_total_alpha": float("nan"), "n_valid": 0.0}
    sel = valid & early
    n_sel = int(np.count_nonzero(sel))
    if n_sel < int(half_min):
        empty["n_valid"] = float(n_sel)
        return empty
    return {
        "alpha_ln": _ln_diff(power_r[sel], power_l[sel]),
        "cq_imbalance": float(np.mean(cq_r[sel] - cq_l[sel])),
        "min_cq": float(np.mean(np.minimum(cq_l[sel], cq_r[sel]))),
        "log_total_alpha": _log_mean_alpha(power_r[sel], power_l[sel]),
        "n_valid": float(n_sel),
    }


def _empty_pair_metrics(n_epochs: int) -> Dict[str, float]:
    out = {field: float("nan") for field in PAIR_FIELDS}
    out["n_valid_epochs"] = 0.0
    out["n_epochs"] = float(n_epochs)
    out["valid_fraction"] = 0.0 if n_epochs > 0 else float("nan")
    out["n_valid_early"] = 0.0
    out["n_valid_late"] = 0.0
    return out


def score_homologous_pairs(eeg: Mapping[str, np.ndarray], cq: Mapping[str, np.ndarray], sfreq: float, *, motion_bad: Optional[np.ndarray] = None, epoch_sec: float = EPOCH_SEC, min_cq: float = MIN_CQ, min_cq_fraction: float = MIN_CQ_FRACTION, min_valid_epochs: int = MIN_VALID_EPOCHS, flat_std_uv: float = FLAT_STD_UV, outlier_abs_uv: float = OUTLIER_ABS_UV, motion_bad_fraction: float = MOTION_BAD_FRACTION, pairs: Sequence[Tuple[str, str, str]] = HOMOLOGOUS_PAIRS) -> Dict[str, Any]:
    """Score each homologous pair. Channels are 1d and already time-aligned. Laterality is NaN below ``min_valid_epochs``."""
    if float(sfreq) <= 0.0:
        raise ValueError(f"sfreq must be positive, got {sfreq}")
    lengths = [int(np.asarray(v).shape[0]) for v in list(eeg.values()) + list(cq.values())]
    if motion_bad is not None:
        lengths.append(int(np.asarray(motion_bad).shape[0]))
    if not lengths:
        raise ValueError("score_homologous_pairs requires at least one channel")
    n = int(min(lengths))
    if len(set(lengths)) != 1:
        raise ValueError(f"EEG, CQ, and motion arrays must share one length, got {sorted(set(lengths))}")
    epoch_len = int(round(float(epoch_sec) * float(sfreq)))
    if epoch_len < 16:
        raise ValueError(f"epoch length {epoch_len} samples is below 16 (epoch_sec={epoch_sec}, sfreq={sfreq})")
    n_epochs = int(n // epoch_len)
    usable = n_epochs * epoch_len
    metrics: Dict[str, float] = {}
    if n_epochs == 0:
        for _left, _right, pair_id in pairs:
            for field, value in _empty_pair_metrics(0).items():
                metrics[pair_column(pair_id, field)] = value
        ## END for _left, _right, pair_id in pairs...
        metrics["eeg_unit"] = "empty"
        return metrics

    channel_names = sorted(set(eeg) | set(cq))
    eeg_stack = []
    cq_stack = []
    used_names = []
    for name in channel_names:
        if name not in eeg or name not in cq:
            continue
        eeg_stack.append(np.asarray(eeg[name], dtype=np.float64).reshape(-1)[:usable])
        cq_stack.append(np.asarray(cq[name], dtype=np.float64).reshape(-1)[:usable])
        used_names.append(name)
    ## END for name in channel_names...

    if eeg_stack:
        eeg_uv, unit = samples_to_microvolts(np.vstack(eeg_stack))
        cq_mat = np.vstack(cq_stack)
    else:
        eeg_uv = np.zeros((0, usable), dtype=np.float64)
        cq_mat = np.zeros((0, usable), dtype=np.float64)
        unit = "empty"
    by_name = {name: i for i, name in enumerate(used_names)}

    if motion_bad is None:
        motion_frac = np.zeros(n_epochs, dtype=np.float64)
    else:
        mot = np.asarray(motion_bad, dtype=bool).reshape(-1)[:usable].reshape(n_epochs, epoch_len)
        motion_frac = np.mean(mot, axis=1)
    motion_ok = motion_frac <= float(motion_bad_fraction)
    early_epoch = (np.arange(n_epochs) * epoch_len) < (usable / 2.0)
    half_min = max(1, int(min_valid_epochs) // 2)

    for left_name, right_name, pair_id in pairs:
        base = _empty_pair_metrics(n_epochs)
        if left_name not in by_name or right_name not in by_name:
            for field, value in base.items():
                metrics[pair_column(pair_id, field)] = value
            ## END for field, value in base.items()...
            continue
        left = eeg_uv[by_name[left_name]].reshape(n_epochs, epoch_len)
        right = eeg_uv[by_name[right_name]].reshape(n_epochs, epoch_len)
        cq_l = cq_mat[by_name[left_name]].reshape(n_epochs, epoch_len)
        cq_r = cq_mat[by_name[right_name]].reshape(n_epochs, epoch_len)
        left_ok = _epoch_channel_ok(left, cq_l, min_cq=min_cq, min_cq_fraction=min_cq_fraction, flat_std_uv=flat_std_uv, outlier_abs_uv=outlier_abs_uv)
        right_ok = _epoch_channel_ok(right, cq_r, min_cq=min_cq, min_cq_fraction=min_cq_fraction, flat_std_uv=flat_std_uv, outlier_abs_uv=outlier_abs_uv)
        valid = left_ok & right_ok & motion_ok
        n_valid = int(np.count_nonzero(valid))
        base["n_valid_epochs"] = float(n_valid)
        base["valid_fraction"] = float(n_valid / n_epochs) if n_epochs else float("nan")
        if n_valid > 0:
            freq, psd_l = _periodogram_density(left, float(sfreq))
            _freq_r, psd_r = _periodogram_density(right, float(sfreq))
            alpha_l = _band_power(freq, psd_l, BANDS["alpha"])
            alpha_r = _band_power(freq, psd_r, BANDS["alpha"])
            theta_l = _band_power(freq, psd_l, BANDS["theta"])
            theta_r = _band_power(freq, psd_r, BANDS["theta"])
            beta_l = _band_power(freq, psd_l, BANDS["beta"])
            beta_r = _band_power(freq, psd_r, BANDS["beta"])
            cq_l_mean = np.nanmean(cq_l, axis=1)
            cq_r_mean = np.nanmean(cq_r, axis=1)
            if n_valid >= int(min_valid_epochs):
                base["alpha_ln"] = _ln_diff(alpha_r[valid], alpha_l[valid])
                base["theta_ln"] = _ln_diff(theta_r[valid], theta_l[valid])
                base["beta_ln"] = _ln_diff(beta_r[valid], beta_l[valid])
                base["log_total_alpha"] = _log_mean_alpha(alpha_r[valid], alpha_l[valid])
            base["cq_left"] = float(np.nanmean(cq_l_mean[valid]))
            base["cq_right"] = float(np.nanmean(cq_r_mean[valid]))
            base["cq_imbalance"] = float(np.nanmean(cq_r_mean[valid] - cq_l_mean[valid]))
            base["min_cq"] = float(np.nanmean(np.minimum(cq_l_mean[valid], cq_r_mean[valid])))
            early = _half_summary(valid, early_epoch, alpha_r, alpha_l, cq_r_mean, cq_l_mean, half_min=half_min)
            late = _half_summary(valid, ~early_epoch, alpha_r, alpha_l, cq_r_mean, cq_l_mean, half_min=half_min)
            base["alpha_early"] = early["alpha_ln"]
            base["alpha_late"] = late["alpha_ln"]
            base["cq_imbalance_early"] = early["cq_imbalance"]
            base["cq_imbalance_late"] = late["cq_imbalance"]
            base["min_cq_early"] = early["min_cq"]
            base["min_cq_late"] = late["min_cq"]
            base["log_total_alpha_early"] = early["log_total_alpha"]
            base["log_total_alpha_late"] = late["log_total_alpha"]
            base["n_valid_early"] = early["n_valid"]
            base["n_valid_late"] = late["n_valid"]
        for field, value in base.items():
            metrics[pair_column(pair_id, field)] = float(value)
        ## END for field, value in base.items()...
    ## END for left_name, right_name, pair_id in pairs...

    metrics["eeg_unit"] = unit
    return metrics


def ols_term(y: np.ndarray, x_columns: np.ndarray, term_index: int = 1) -> Dict[str, float]:
    """OLS slope and two-sided t p-value for one column of ``x_columns`` (no intercept column; intercept is added).

    Rows with a non-finite value are dropped. Covariate columns with no variance are dropped, except the requested term.
    """
    y_arr = np.asarray(y, dtype=np.float64).reshape(-1)
    x_arr = np.asarray(x_columns, dtype=np.float64)
    if x_arr.ndim == 1:
        x_arr = x_arr.reshape(-1, 1)
    if x_arr.shape[0] != y_arr.shape[0]:
        raise ValueError(f"ols_term: y length {y_arr.shape[0]} != x rows {x_arr.shape[0]}")
    term_index = int(term_index)
    if term_index < 0 or term_index >= x_arr.shape[1]:
        raise ValueError(f"ols_term: term_index {term_index} outside 0..{x_arr.shape[1] - 1}")
    finite = np.isfinite(y_arr) & np.all(np.isfinite(x_arr), axis=1)
    y_f = y_arr[finite]
    x_f = x_arr[finite]
    n = int(y_f.shape[0])
    empty = {"slope": float("nan"), "p_value": float("nan"), "n": float(n), "r_value": float("nan")}
    if n < 3 or float(np.std(x_f[:, term_index])) == 0.0 or float(np.std(y_f)) == 0.0:
        return empty
    keep = [term_index]
    for col in range(x_f.shape[1]):
        if col == term_index:
            continue
        if float(np.std(x_f[:, col])) > 1e-8:
            keep.append(col)
    ## END for col in range(x_f.shape[1])...
    x_keep = x_f[:, keep]
    design = np.column_stack([np.ones(n), x_keep])
    try:
        beta, _residuals, _rank, _sv = np.linalg.lstsq(design, y_f, rcond=None)
        xtx = design.T @ design
        xtx_inv = np.linalg.inv(xtx)
    except np.linalg.LinAlgError:
        return empty
    fitted = design @ beta
    resid = y_f - fitted
    dof = int(n - design.shape[1])
    term_pos = 1 + keep.index(term_index)
    slope = float(beta[term_pos])
    ss_tot = float(np.sum((y_f - np.mean(y_f)) ** 2))
    ss_res = float(np.sum(resid ** 2))
    r_value = float(np.sqrt(max(0.0, 1.0 - ss_res / ss_tot))) if ss_tot > 0.0 else float("nan")
    if dof <= 0:
        return {"slope": slope, "p_value": float("nan"), "n": float(n), "r_value": r_value}
    sigma2 = ss_res / float(dof)
    se2 = float(sigma2 * xtx_inv[term_pos, term_pos])
    if not np.isfinite(se2) or se2 <= 0.0:
        return {"slope": slope, "p_value": float("nan"), "n": float(n), "r_value": r_value}
    t_stat = slope / float(np.sqrt(se2))
    try:
        from scipy import stats as scipy_stats
        p_value = float(2.0 * scipy_stats.t.sf(abs(t_stat), dof))
    except Exception:
        p_value = float("nan")
    return {"slope": slope, "p_value": p_value, "n": float(n), "r_value": r_value}


def ols_intercept(y: np.ndarray, covariates: Optional[np.ndarray] = None) -> Dict[str, float]:
    """Intercept and its two-sided t p-value. Constant covariate columns are dropped."""
    y_arr = np.asarray(y, dtype=np.float64).reshape(-1)
    if covariates is None:
        cov = np.zeros((y_arr.shape[0], 0), dtype=np.float64)
    else:
        cov = np.asarray(covariates, dtype=np.float64)
        if cov.ndim == 1:
            cov = cov.reshape(-1, 1)
        if cov.shape[0] != y_arr.shape[0]:
            raise ValueError(f"ols_intercept: y length {y_arr.shape[0]} != covariate rows {cov.shape[0]}")
    if cov.shape[1] == 0:
        finite = np.isfinite(y_arr)
    else:
        finite = np.isfinite(y_arr) & np.all(np.isfinite(cov), axis=1)
    y_f = y_arr[finite]
    cov_f = cov[finite] if cov.shape[1] else np.zeros((int(y_f.shape[0]), 0), dtype=np.float64)
    n = int(y_f.shape[0])
    empty = {"intercept": float("nan"), "p_value": float("nan"), "n": float(n)}
    if n < 3:
        return empty
    keep = [col for col in range(cov_f.shape[1]) if float(np.std(cov_f[:, col])) > 1e-8]
    pieces = [np.ones(n)]
    if keep:
        pieces.append(cov_f[:, keep])
    design = np.column_stack(pieces)
    try:
        beta, _residuals, _rank, _sv = np.linalg.lstsq(design, y_f, rcond=None)
        xtx_inv = np.linalg.inv(design.T @ design)
    except np.linalg.LinAlgError:
        return empty
    resid = y_f - (design @ beta)
    dof = int(n - design.shape[1])
    intercept = float(beta[0])
    if dof <= 0:
        return {"intercept": intercept, "p_value": float("nan"), "n": float(n)}
    se2 = float(np.sum(resid ** 2) / float(dof) * xtx_inv[0, 0])
    if not np.isfinite(se2) or se2 <= 0.0:
        return {"intercept": intercept, "p_value": float("nan"), "n": float(n)}
    t_stat = intercept / float(np.sqrt(se2))
    try:
        from scipy import stats as scipy_stats
        p_value = float(2.0 * scipy_stats.t.sf(abs(t_stat), dof))
    except Exception:
        p_value = float("nan")
    return {"intercept": intercept, "p_value": p_value, "n": float(n)}


def compare_raw_and_controlled_slopes(y: np.ndarray, time_x: np.ndarray, cq_imbalance: np.ndarray, min_cq: np.ndarray, log_total_alpha: np.ndarray) -> Dict[str, float]:
    """Time slope of ``y`` alone, and the same slope after CQ imbalance, min CQ, and log alpha level."""
    y_arr = np.asarray(y, dtype=np.float64).reshape(-1)
    time_arr = np.asarray(time_x, dtype=np.float64).reshape(-1)
    raw = ols_term(y_arr, time_arr, term_index=0)
    both = np.isfinite(y_arr) & np.isfinite(time_arr)
    if int(np.count_nonzero(both)) >= 3 and float(np.std(time_arr[both])) > 0.0 and float(np.std(y_arr[both])) > 0.0:
        raw_r = float(np.corrcoef(time_arr[both], y_arr[both])[0, 1])
    else:
        raw_r = float("nan")
    cov = np.column_stack([
        time_arr,
        np.asarray(cq_imbalance, dtype=np.float64).reshape(-1),
        np.asarray(min_cq, dtype=np.float64).reshape(-1),
        np.asarray(log_total_alpha, dtype=np.float64).reshape(-1),
    ])
    controlled = ols_term(y_arr, cov, term_index=0)
    return {
        "n": raw["n"],
        "slope_raw": raw["slope"],
        "p_raw": raw["p_value"],
        "r_raw": raw_r,
        "slope_controlled": controlled["slope"],
        "p_controlled": controlled["p_value"],
        "n_controlled": controlled["n"],
    }


__all__ = [
    "BANDS",
    "EPOCH_SEC",
    "FLAT_STD_UV",
    "HOMOLOGOUS_PAIRS",
    "LATERALITY_BANDS",
    "MIN_CQ",
    "MIN_CQ_FRACTION",
    "MIN_VALID_EPOCHS",
    "MOTION_BAD_FRACTION",
    "OUTLIER_ABS_UV",
    "PAIR_FIELDS",
    "PRIMARY_PAIR_ID",
    "UV_SCALE_STD_THRESHOLD",
    "compare_raw_and_controlled_slopes",
    "ols_intercept",
    "ols_term",
    "pair_column",
    "samples_to_microvolts",
    "score_homologous_pairs",
    "scoring_params_digest",
    "step_hold_align",
]
