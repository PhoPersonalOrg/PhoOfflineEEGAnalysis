"""Shared scalar / spectrogram metric helpers for cross-session analyses."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Set

import numpy as np
import pandas as pd

from phoofflineeeganalysis.analysis.weekday_pair_comparison import DAILY_NON_METRIC_COLUMNS, NON_METRIC_COLUMNS, MondayTuesdayComparison, _metric_columns, _weighted_nanmean

FOCUS_METRICS = [
    "alpha_rel",
    "beta_rel",
    "theta_rel",
    "delta_rel",
    "alpha_theta_ratio",
    "beta_alpha_ratio",
    "dominant_freq_hz",
    "total_power_1.0_to_40.0_hz",
    "cog_session_iaf_hz",
    "cog_aperiodic_exponent_mean",
    "cog_alpha_beta_ratio_mean",
    "cog_alpha_suppression_mean_db",
]


def safe_div(n: float, d: float) -> float:
    return float(n / d) if np.isfinite(n) and np.isfinite(d) and d != 0 else float("nan")


def band_masks(freqs: np.ndarray) -> Dict[str, np.ndarray]:
    return {
        "delta": (freqs >= 1.0) & (freqs < 4.0),
        "theta": (freqs >= 4.0) & (freqs < 8.0),
        "alpha": (freqs >= 8.0) & (freqs < 13.0),
        "beta": (freqs >= 13.0) & (freqs < 30.0),
        "total": (freqs >= 1.0) & (freqs <= 40.0),
    }


def metrics_from_Sxx_slice(Sxx: np.ndarray, freqs: np.ndarray) -> Dict[str, float]:
    """Sxx shape (n_ch, n_freq[, n_time]); mean over channels and optional time."""
    masks = band_masks(freqs)
    if Sxx.ndim == 3:
        vals = np.nanmean(Sxx, axis=(0, 2))
    else:
        vals = np.nanmean(Sxx, axis=0)
    total = float(np.nanmean(vals[masks["total"]])) if np.any(masks["total"]) else float("nan")
    delta = float(np.nanmean(vals[masks["delta"]])) if np.any(masks["delta"]) else float("nan")
    theta = float(np.nanmean(vals[masks["theta"]])) if np.any(masks["theta"]) else float("nan")
    alpha = float(np.nanmean(vals[masks["alpha"]])) if np.any(masks["alpha"]) else float("nan")
    beta = float(np.nanmean(vals[masks["beta"]])) if np.any(masks["beta"]) else float("nan")
    dom = float("nan")
    if np.any(masks["total"]):
        band_vals = vals[masks["total"]]
        band_f = freqs[masks["total"]]
        if np.any(np.isfinite(band_vals)):
            dom = float(band_f[int(np.nanargmax(band_vals))])
    return {
        "total_power_1.0_to_40.0_hz": total,
        "delta_power": delta,
        "theta_power": theta,
        "alpha_power": alpha,
        "beta_power": beta,
        "delta_rel": safe_div(delta, total),
        "theta_rel": safe_div(theta, total),
        "alpha_rel": safe_div(alpha, total),
        "beta_rel": safe_div(beta, total),
        "alpha_theta_ratio": safe_div(alpha, theta),
        "beta_alpha_ratio": safe_div(beta, alpha),
        "dominant_freq_hz": dom,
    }


def metric_columns(sessions_df: pd.DataFrame) -> List[str]:
    return _metric_columns(sessions_df)


def aggregate_daily_metrics(sessions_df: pd.DataFrame) -> pd.DataFrame:
    return MondayTuesdayComparison.aggregate_daily_metrics(sessions_df)


def enrich_metrics_with_local_time(sessions_df: pd.DataFrame, *, timezone_name: str = "America/Los_Angeles") -> pd.DataFrame:
    """Ensure meas_date_utc / local_date / weekday columns exist (mirrors MondayTuesdayComparison.load_session_metrics post-load)."""
    from zoneinfo import ZoneInfo

    df = sessions_df.copy()
    if "meas_date_utc" not in df.columns:
        if "meas_date" not in df.columns:
            raise ValueError("metrics frame needs meas_date or meas_date_utc")
        meas_utc = pd.to_datetime(df["meas_date"], errors="coerce", utc=True)
        df = df.loc[meas_utc.notna()].copy()
        meas_utc = meas_utc.loc[meas_utc.notna()]
        df["meas_date_utc"] = meas_utc
    else:
        df["meas_date_utc"] = pd.to_datetime(df["meas_date_utc"], errors="coerce", utc=True)
        df = df.loc[df["meas_date_utc"].notna()].copy()
    local_tz = ZoneInfo(timezone_name)
    meas_local = df["meas_date_utc"].dt.tz_convert(local_tz)
    df["meas_date_local"] = meas_local.dt.strftime("%Y-%m-%d %H:%M:%S")
    df["local_date"] = meas_local.dt.strftime("%Y-%m-%d")
    df["weekday"] = meas_local.dt.weekday
    df["weekday_name"] = meas_local.dt.day_name()
    return df.reset_index(drop=True)


__all__ = [
    "FOCUS_METRICS",
    "NON_METRIC_COLUMNS",
    "DAILY_NON_METRIC_COLUMNS",
    "safe_div",
    "band_masks",
    "metrics_from_Sxx_slice",
    "metric_columns",
    "aggregate_daily_metrics",
    "enrich_metrics_with_local_time",
    "_weighted_nanmean",
]
