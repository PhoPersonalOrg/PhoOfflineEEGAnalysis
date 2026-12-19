"""Time-of-day, weekday, calendar, wake, and within-session head-movement trends."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

import numpy as np
import pandas as pd
from scipy import stats as scipy_stats

from phoofflineeeganalysis.analysis.cross_session.analyses.lateralization_trends import format_clock_12h, hour_bucket_label
from phoofflineeeganalysis.analysis.cross_session.metrics import enrich_metrics_with_local_time
from phoofflineeeganalysis.analysis.cross_session.protocol import DEFAULT_TIMEZONE, HEAD_MOTION_FEATURE_SET, SESSION_SUMMARY_FEATURE_SET, CohortContext, CohortResult, CrossSessionAnalysis
from phoofflineeeganalysis.analysis.cross_session.registry import register_cross_session

CAVEAT = "One person, no task or eyes-open marker. Stillness can be focused work as easily as fatigue, and a movement bout is not a tiredness label. Headset-off time is excluded. Never-worn recordings set the stillness floor and are left out of the fits. Legacy gyro recordings stay stored but are left out of the fits: after removing each axis median their rate still sits near 60 deg/s, so they are not on the same scale as quaternion rate. The comparable window is the quaternion recordings, from late November 2026. Synced duplicate files and a second copy of the same filename are left out."
MIN_SESSIONS_FOR_TREND = 8
WAKE_GAP_HOURS = 5.0
EEG_ASSOCIATIONS: Tuple[str, ...] = ("theta_rel", "alpha_theta_ratio", "cog_aperiodic_exponent_mean")
TREND_FEATURES: Tuple[Tuple[str, str], ...] = (
    ("ang_bout_rate_per_min", "angular movement bouts per minute"),
    ("acc_bout_rate_per_min", "linear-accel bouts per minute"),
    ("ang_rms_dps", "worn angular-rate RMS (deg/s)"),
    ("ang_p95_dps", "worn angular-rate 95th percentile (deg/s)"),
    ("lin_acc_rms_g", "worn linear-accel RMS (g)"),
    ("mean_still_sec", "mean still-bout length (s)"),
    ("static_frac_10s", "fraction of worn time still >= 10 s"),
)
EARLY_LATE: Tuple[Tuple[str, str, str], ...] = (
    ("ang_bout_rate_per_min", "early_ang_bout_rate_per_min", "late_ang_bout_rate_per_min"),
    ("acc_bout_rate_per_min", "early_acc_bout_rate_per_min", "late_acc_bout_rate_per_min"),
    ("ang_rms_dps", "early_ang_rms_dps", "late_ang_rms_dps"),
    ("lin_acc_rms_g", "early_lin_acc_rms_g", "late_lin_acc_rms_g"),
    ("mean_still_sec", "early_mean_still_sec", "late_mean_still_sec"),
    ("static_frac_10s", "early_static_frac_10s", "late_static_frac_10s"),
)


def _night_overlap_hours(gap_start: Any, gap_end: Any, tz: Any) -> float:
    if pd.isna(gap_start) or pd.isna(gap_end) or gap_end <= gap_start:
        return 0.0
    start = gap_start.tz_convert(tz)
    end = gap_end.tz_convert(tz)
    total = 0.0
    day = (start - pd.Timedelta(days=1)).normalize()
    while day <= end.normalize():
        window_start = day
        window_end = day + pd.Timedelta(hours=8)
        total += max(0.0, (min(end, window_end) - max(start, window_start)).total_seconds() / 3600.0)
        day = (day + pd.Timedelta(days=1, hours=3)).normalize()
    return float(total)


def assign_wake_hours(metrics: pd.DataFrame, timezone_name: str = DEFAULT_TIMEZONE, gap_hours: float = WAKE_GAP_HOURS) -> pd.DataFrame:
    """Hours since a wake period that starts after a >=5 h gap covering >=1 h of local 0:00-8:00."""
    from zoneinfo import ZoneInfo

    out = metrics.copy()
    out["hours_since_wake_period_start"] = np.nan
    if out.empty or "meas_date_utc" not in out.columns:
        return out
    out["start_utc"] = pd.to_datetime(out["meas_date_utc"], utc=True, errors="coerce")
    out = out.sort_values("start_utc", kind="stable")
    if "duration_s" in out.columns:
        duration = pd.to_numeric(out["duration_s"], errors="coerce").fillna(0.0)
    else:
        duration = pd.Series(0.0, index=out.index)
    ends = out["start_utc"] + pd.to_timedelta(duration, unit="s")
    prev_end = ends.cummax().shift(1)
    gap_h = (out["start_utc"] - prev_end).dt.total_seconds() / 3600.0
    tz = ZoneInfo(timezone_name)
    night_h = []
    for gap_start, gap_end in zip(prev_end, out["start_utc"]):
        night_h.append(_night_overlap_hours(gap_start, gap_end, tz))
    ## END for gap_start, gap_end in zip(prev_end, out["start_utc"])...

    night = pd.Series(night_h, index=out.index)
    new_period = gap_h.isna() | ((gap_h >= float(gap_hours)) & (night >= 1.0))
    out["wake_period_id"] = new_period.cumsum().astype(int)
    first = out.groupby("wake_period_id")["start_utc"].transform("min")
    out["hours_since_wake_period_start"] = (out["start_utc"] - first).dt.total_seconds() / 3600.0
    return out


def _numeric_col(frame: pd.DataFrame, name: str) -> np.ndarray:
    if name not in frame.columns:
        return np.full(len(frame), np.nan, dtype=float)
    return pd.to_numeric(frame[name], errors="coerce").to_numpy(dtype=float)


def _linreg(x: np.ndarray, y: np.ndarray) -> Dict[str, float]:
    mask = np.isfinite(x) & np.isfinite(y)
    n = int(np.count_nonzero(mask))
    if n < 3 or float(np.std(x[mask])) == 0.0 or float(np.std(y[mask])) == 0.0:
        return {"n": float(n), "slope": float("nan"), "p": float("nan"), "r": float("nan")}
    slope, _intercept, r_value, p_value, _se = scipy_stats.linregress(x[mask], y[mask])
    return {"n": float(n), "slope": float(slope), "p": float(p_value), "r": float(r_value)}


def _reading(n: float, p_value: float, slope: float) -> str:
    if not np.isfinite(n) or n < MIN_SESSIONS_FOR_TREND:
        return "too few sessions"
    if np.isfinite(p_value) and p_value < 0.05 and np.isfinite(slope) and slope > 0.0:
        return "increases"
    if np.isfinite(p_value) and p_value < 0.05 and np.isfinite(slope) and slope < 0.0:
        return "decreases"
    return "not significant"


def _prepare_metrics(metrics: pd.DataFrame, timezone_name: str) -> pd.DataFrame:
    from zoneinfo import ZoneInfo

    frame = metrics.copy()
    if "meas_date" in frame.columns:
        parsed = pd.to_datetime(frame["meas_date"], utc=True, errors="coerce", format="ISO8601")
        if "meas_date_utc" not in frame.columns:
            frame["meas_date_utc"] = parsed
        else:
            existing = pd.to_datetime(frame["meas_date_utc"], utc=True, errors="coerce")
            frame["meas_date_utc"] = existing.fillna(parsed)
    if "local_date" not in frame.columns and "meas_date_utc" in frame.columns:
        frame = enrich_metrics_with_local_time(frame, timezone_name=timezone_name)
    frame = assign_wake_hours(frame, timezone_name=timezone_name)
    if "meas_date_utc" in frame.columns:
        local = pd.to_datetime(frame["meas_date_utc"], utc=True, errors="coerce").dt.tz_convert(ZoneInfo(timezone_name))
        frame["start_12h"] = [format_clock_12h(ts, timezone_name) if pd.notna(ts) else "" for ts in frame["meas_date_utc"]]
    else:
        local = pd.Series(pd.NaT, index=frame.index)
        frame["start_12h"] = ""
    frame["hour_frac"] = local.dt.hour + local.dt.minute / 60.0 + local.dt.second / 3600.0
    frame["hour_label"] = [hour_bucket_label(int(h)) if pd.notna(h) else "" for h in local.dt.hour]
    if "weekday" not in frame.columns:
        frame["weekday"] = local.dt.weekday
    dates = pd.to_datetime(frame["local_date"], errors="coerce") if "local_date" in frame.columns else local.dt.tz_localize(None).dt.normalize()
    frame["calendar_ord"] = dates.map(lambda d: float(d.toordinal()) if pd.notna(d) else np.nan)
    return frame


def _worn_only(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty or "never_worn" not in frame.columns:
        return frame
    flag = pd.to_numeric(frame["never_worn"], errors="coerce").fillna(0.0)
    return frame.loc[flag < 0.5].copy()



def _drop_duplicate_recordings(frame: pd.DataFrame) -> pd.DataFrame:
    """Drop `_synced` twins and a second stored path of the same filename and start time."""
    if frame.empty:
        return frame
    name = frame["xdf_filename"].astype(str) if "xdf_filename" in frame.columns else pd.Series("", index=frame.index)
    path = frame["_xdf_path"].astype(str) if "_xdf_path" in frame.columns else name
    keep = ~name.str.contains("_synced", regex=False) & ~path.str.contains("_synced", regex=False)
    out = frame.loc[keep].copy()
    if "xdf_filename" in out.columns and "meas_date" in out.columns and not out.empty:
        out = out.drop_duplicates(subset=["xdf_filename", "meas_date"], keep="last")
    return out


def _stored_head_motion(timezone_name: str, start_local: Any, end_local: Any) -> pd.DataFrame:
    """Every stored head_motion_v1 row in the local window.

    The cohort path list resolves some Dropbox files to a different drive letter than the
    path used when the series was stored, which drops the Flutter ``recording.xdf`` sessions.
    """
    from phoofflineeeganalysis.analysis.cross_session.feature_store import SessionFeatureStore
    from phoofflineeeganalysis.offline_data_manager.service import OfflineDataManagerService

    frame = SessionFeatureStore(paths=OfflineDataManagerService().paths).load_frame(feature_set_id=HEAD_MOTION_FEATURE_SET)
    if frame.empty or "meas_date" not in frame.columns:
        return frame
    frame = _drop_duplicate_recordings(frame)
    frame = _prepare_metrics(frame, timezone_name)
    if "local_date" not in frame.columns:
        return frame
    if start_local is not None:
        start_s = start_local.isoformat() if hasattr(start_local, "isoformat") else str(start_local)[:10]
        frame = frame.loc[frame["local_date"] >= start_s]
    if end_local is not None:
        end_s = end_local.isoformat() if hasattr(end_local, "isoformat") else str(end_local)[:10]
        frame = frame.loc[frame["local_date"] <= end_s]
    return frame.copy()


def _quaternion_worn(frame: pd.DataFrame) -> pd.DataFrame:
    """Worn quaternion sessions. Legacy gyro magnitude is a different scale and stays out of the fits."""
    worn = _worn_only(frame)
    if worn.empty or "motion_kind" not in worn.columns:
        return worn
    return worn.loc[worn["motion_kind"].astype(str) == "quaternion"].copy()


def _attach_eeg_summaries(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty or "_xdf_path" not in frame.columns:
        return frame
    if all(col in frame.columns and pd.to_numeric(frame[col], errors="coerce").notna().any() for col in EEG_ASSOCIATIONS):
        return frame
    from phoofflineeeganalysis.analysis.cross_session.feature_store import SessionFeatureStore
    from phoofflineeeganalysis.offline_data_manager.service import OfflineDataManagerService

    summary = SessionFeatureStore(paths=OfflineDataManagerService().paths).load_frame(feature_set_id=SESSION_SUMMARY_FEATURE_SET)
    if summary.empty or "_xdf_path" not in summary.columns:
        return frame
    indexed = summary.drop_duplicates(subset=["_xdf_path"], keep="last").set_index("_xdf_path")
    out = frame.copy()
    for col in EEG_ASSOCIATIONS:
        if col in indexed.columns:
            out[col] = out["_xdf_path"].map(indexed[col])
    ## END for col in EEG_ASSOCIATIONS...

    return out


def _trend_rows(frame: pd.DataFrame) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    series = (
        ("hour", "hour_frac", "per local hour"),
        ("weekday", "weekday", "per weekday (Mon=0)"),
        ("calendar", "calendar_ord", "per calendar day"),
        ("wake", "hours_since_wake_period_start", "per hour since wake-period start"),
    )
    for metric, label in TREND_FEATURES:
        y = _numeric_col(frame, metric)
        for series_id, x_col, x_unit in series:
            if x_col not in frame.columns:
                continue
            fit = _linreg(pd.to_numeric(frame[x_col], errors="coerce").to_numpy(dtype=float), y)
            rows.append({"series": series_id, "x_unit": x_unit, "metric": metric, "label": label, "n": fit["n"], "slope": fit["slope"], "p": fit["p"], "r": fit["r"], "reading": _reading(fit["n"], fit["p"], fit["slope"])})
        ## END for series_id, x_col, x_unit in series...
    ## END for metric, label in TREND_FEATURES...

    return rows


def _within_rows(frame: pd.DataFrame) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for metric, early_col, late_col in EARLY_LATE:
        early = _numeric_col(frame, early_col)
        late = _numeric_col(frame, late_col)
        both = np.isfinite(early) & np.isfinite(late)
        n = int(np.count_nonzero(both))
        delta = late - early
        mean_delta = float(np.mean(delta[both])) if n else float("nan")
        if n >= 3 and float(np.std(early[both])) + float(np.std(late[both])) > 0.0:
            p_raw = float(scipy_stats.ttest_rel(late[both], early[both], nan_policy="omit").pvalue)
        else:
            p_raw = float("nan")
        rows.append({
            "series": "within_session",
            "x_unit": "late half minus early half",
            "metric": metric,
            "label": f"late minus early {metric}",
            "n": float(n),
            "mean_early": float(np.mean(early[both])) if n else float("nan"),
            "mean_late": float(np.mean(late[both])) if n else float("nan"),
            "slope": mean_delta,
            "p": p_raw,
            "r": float("nan"),
            "reading": _reading(float(n), p_raw, mean_delta),
        })
    ## END for metric, early_col, late_col in EARLY_LATE...

    return rows


def _association_rows(frame: pd.DataFrame) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for metric, label in TREND_FEATURES:
        x = _numeric_col(frame, metric)
        for eeg_col in EEG_ASSOCIATIONS:
            y = _numeric_col(frame, eeg_col)
            mask = np.isfinite(x) & np.isfinite(y)
            n = int(np.count_nonzero(mask))
            if n >= 3 and float(np.std(x[mask])) > 0.0 and float(np.std(y[mask])) > 0.0:
                r_value, p_value = scipy_stats.spearmanr(x[mask], y[mask])
                r_value = float(r_value)
                p_value = float(p_value)
            else:
                r_value = float("nan")
                p_value = float("nan")
            rows.append({"metric": metric, "label": label, "eeg_metric": eeg_col, "n": float(n), "spearman_r": r_value, "p": p_value, "reading": _reading(float(n), p_value, r_value)})
        ## END for eeg_col in EEG_ASSOCIATIONS...
    ## END for metric, label in TREND_FEATURES...

    return rows


def _plot_series(frame: pd.DataFrame, x_col: str, y_col: str, plots_dir: Path, filename: str, xlabel: str, ylabel: str) -> Optional[Path]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    if x_col not in frame.columns or y_col not in frame.columns:
        return None
    x = pd.to_numeric(frame[x_col], errors="coerce")
    y = pd.to_numeric(frame[y_col], errors="coerce")
    mask = x.notna() & y.notna()
    if int(mask.sum()) < 2:
        return None
    fig, ax = plt.subplots(figsize=(6.5, 4.0))
    ax.scatter(x[mask], y[mask], s=18, color="#4878a8", alpha=0.8)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.grid(alpha=0.3)
    fig.tight_layout()
    plots_dir.mkdir(parents=True, exist_ok=True)
    out = plots_dir / filename
    fig.savefig(out, dpi=150)
    plt.close(fig)
    return out


@register_cross_session
class HeadMotionTrends(CrossSessionAnalysis):
    id = "head_motion_trends"
    version = "4"
    viz_version = "1"
    requires_session_goals = ()
    requires_feature_sets = (HEAD_MOTION_FEATURE_SET,)
    default_params = {"timezone": DEFAULT_TIMEZONE}


    def compute(self, ctx: CohortContext) -> CohortResult:
        timezone_name = str(ctx.params.get("timezone", DEFAULT_TIMEZONE))
        empty = {
            "sessions": pd.DataFrame(),
            "worn_sessions": pd.DataFrame(),
            "gyro_excluded": pd.DataFrame(),
            "never_worn": pd.DataFrame(),
            "off_head_suffixes": pd.DataFrame(),
            "trends": pd.DataFrame(),
            "within_session": pd.DataFrame(),
            "eeg_associations": pd.DataFrame(),
            "notes": pd.DataFrame([{"caveat": CAVEAT}]),
        }
        metrics = _stored_head_motion(timezone_name, ctx.params.get("start_local"), ctx.params.get("end_local"))
        if metrics is None or metrics.empty or "ang_rms_dps" not in metrics.columns:
            metrics = ctx.metrics
        if metrics is None or metrics.empty or "ang_rms_dps" not in metrics.columns:
            return CohortResult(tables=empty, meta={"n_sessions": 0, "n_worn": 0, "caveat": CAVEAT})
        if "local_date" in metrics.columns and "hours_since_wake_period_start" in metrics.columns:
            frame = _attach_eeg_summaries(metrics)
        else:
            frame = _attach_eeg_summaries(_prepare_metrics(_drop_duplicate_recordings(metrics), timezone_name))
        worn_all = _worn_only(frame)
        worn = _quaternion_worn(frame)
        gyro = worn_all.loc[worn_all["motion_kind"].astype(str) == "gyro"].copy() if "motion_kind" in worn_all.columns else worn_all.iloc[0:0]
        trends = pd.DataFrame(_trend_rows(worn))
        within = pd.DataFrame(_within_rows(worn))
        associations = pd.DataFrame(_association_rows(worn))
        never = frame.loc[pd.to_numeric(frame["never_worn"], errors="coerce").fillna(0.0) >= 0.5].copy() if "never_worn" in frame.columns else frame.iloc[0:0]
        suffix_cols = [c for c in ("xdf_filename", "local_date", "start_12h", "duration_s", "terminal_off_sec", "mid_off_sec", "off_head_sec", "worn_sec", "motion_kind") if c in frame.columns]
        suffixes = frame.loc[pd.to_numeric(frame.get("terminal_off_sec", pd.Series(0.0, index=frame.index)), errors="coerce").fillna(0.0) >= 2.0, suffix_cols].copy()
        meta = {
            "n_sessions": int(len(frame)),
            "n_worn": int(len(worn)),
            "n_gyro_excluded": int(len(gyro)),
            "n_never_worn": int(len(never)),
            "caveat": CAVEAT,
            "ang_threshold_dps": float(pd.to_numeric(frame["ang_threshold_dps"], errors="coerce").median()) if "ang_threshold_dps" in frame.columns else float("nan"),
            "acc_threshold_g": float(pd.to_numeric(frame["acc_threshold_g"], errors="coerce").median()) if "acc_threshold_g" in frame.columns else float("nan"),
            "threshold_source": str(frame["threshold_source"].iloc[0]) if "threshold_source" in frame.columns and len(frame) else "",
        }
        tables = {
            "sessions": frame,
            "worn_sessions": worn,
            "gyro_excluded": gyro,
            "never_worn": never,
            "off_head_suffixes": suffixes,
            "trends": trends,
            "within_session": within,
            "eeg_associations": associations,
            "notes": pd.DataFrame([{"caveat": CAVEAT, "threshold_source": meta["threshold_source"], "ang_threshold_dps": meta["ang_threshold_dps"], "acc_threshold_g": meta["acc_threshold_g"]}]),
        }
        return CohortResult(tables=tables, meta=meta)



    def render_figures(self, result: CohortResult, *, out_dir: Path, params: Mapping[str, Any]) -> List[Path]:
        frame = _quaternion_worn(result.tables.get("worn_sessions", result.tables.get("sessions", pd.DataFrame())))
        if frame is None or frame.empty:
            return []
        plots_dir = Path(out_dir) / "plots"
        written: List[Path] = []
        specs = (
            ("calendar_ord", "ang_bout_rate_per_min", "calendar_ang_rate.png", "calendar day", "angular bouts per minute"),
            ("calendar_ord", "static_frac_10s", "calendar_static_frac.png", "calendar day", "fraction still >= 10 s"),
            ("calendar_ord", "mean_still_sec", "calendar_mean_still.png", "calendar day", "mean still bout (s)"),
            ("hour_frac", "ang_p95_dps", "hour_ang_p95.png", "local hour", "angular-rate 95th percentile (deg/s)"),
            ("hours_since_wake_period_start", "ang_bout_rate_per_min", "wake_ang_rate.png", "hours since wake-period start", "angular bouts per minute"),
            ("weekday", "static_frac_10s", "weekday_static_frac.png", "weekday (Mon=0)", "fraction still >= 10 s"),
        )
        for x_col, y_col, filename, xlabel, ylabel in specs:
            path = _plot_series(frame, x_col, y_col, plots_dir, filename, xlabel, ylabel)
            if path is not None:
                written.append(path)
        ## END for x_col, y_col, filename, xlabel, ylabel in specs...

        within = result.tables.get("within_session")
        if within is not None and not within.empty and "mean_early" in within.columns:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt

            fig, ax = plt.subplots(figsize=(7.5, 4.2))
            xpos = np.arange(len(within))
            ax.bar(xpos - 0.15, within["mean_early"], width=0.3, label="early half", color="#4878a8")
            ax.bar(xpos + 0.15, within["mean_late"], width=0.3, label="late half", color="#c47b2b")
            ax.set_xticks(xpos)
            ax.set_xticklabels(within["metric"].tolist(), rotation=30, ha="right")
            ax.set_ylabel("feature value")
            ax.set_title("Within-session early vs late head movement")
            ax.legend(frameon=False)
            fig.tight_layout()
            plots_dir.mkdir(parents=True, exist_ok=True)
            out = plots_dir / "within_session_head_motion.png"
            fig.savefig(out, dpi=150)
            plt.close(fig)
            written.append(out)
        return written


    def build_interactive(self, result: CohortResult, *, params: Mapping[str, Any]):
        return None


__all__ = ["CAVEAT", "HeadMotionTrends", "assign_wake_hours"]
