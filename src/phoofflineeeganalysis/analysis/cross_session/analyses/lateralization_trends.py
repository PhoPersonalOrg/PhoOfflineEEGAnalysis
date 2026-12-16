"""Time-of-day, weekday, calendar, wake, and within-session laterality trends with CQ covariates."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from scipy import stats as scipy_stats

from phoofflineeeganalysis.analysis.cross_session.lateralization import (
    HOMOLOGOUS_PAIRS,
    LATERALITY_BANDS,
    PRIMARY_PAIR_ID,
    compare_raw_and_controlled_slopes,
    ols_intercept,
    pair_column,
)
from phoofflineeeganalysis.analysis.cross_session.metrics import enrich_metrics_with_local_time
from phoofflineeeganalysis.analysis.cross_session.protocol import DEFAULT_TIMEZONE, LATERALIZATION_FEATURE_SET, CohortContext, CohortResult, CrossSessionAnalysis
from phoofflineeeganalysis.analysis.cross_session.registry import register_cross_session
from phoofflineeeganalysis.analysis.cross_session.viz.interactive import panel_dataframe

CAVEAT = "One person, CMS/DRL reference, no eyes-open/closed marker. Alpha laterality is a signal description, not an approach/withdrawal claim. p-values are uncorrected across pairs and time axes."
COVERAGE_R_MIN = 0.30
COVERAGE_P_MAX = 0.05
MIN_SESSIONS_FOR_TREND = 8
WAKE_GAP_HOURS = 5.0

_SERIES = (
    ("hour", "hour_frac", "per local hour"),
    ("weekday", "weekday", "per weekday (Mon=0)"),
    ("calendar", "calendar_ord", "per calendar day"),
    ("wake", "hours_since_wake_period_start", "per hour since wake-period start"),
)


def format_clock_12h(ts: Any, timezone_name: str = DEFAULT_TIMEZONE) -> str:
    parsed = pd.to_datetime(ts, utc=True, errors="coerce")
    if pd.isna(parsed):
        return ""
    local = parsed.tz_convert(ZoneInfo(timezone_name))
    hour = int(local.hour)
    h12 = hour % 12 or 12
    suffix = "a" if hour < 12 else "p"
    return f"{h12}:{int(local.minute):02d}{suffix}"


def hour_bucket_label(hour: int) -> str:
    hour_i = int(hour)
    h12 = hour_i % 12 or 12
    suffix = "a" if hour_i < 12 else "p"
    return f"{h12}{suffix}"


def _night_overlap_hours(gap_start: Any, gap_end: Any, tz: ZoneInfo) -> float:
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


def _coverage_flag(time_x: np.ndarray, valid_fraction: np.ndarray) -> Dict[str, float]:
    mask = np.isfinite(time_x) & np.isfinite(valid_fraction)
    n = int(np.count_nonzero(mask))
    if n < 3 or float(np.std(time_x[mask])) == 0.0 or float(np.std(valid_fraction[mask])) == 0.0:
        return {"valid_fraction_r": float("nan"), "valid_fraction_p": float("nan"), "coverage_tracks_time": 0.0}
    _slope, _intercept, r_value, p_value, _se = scipy_stats.linregress(time_x[mask], valid_fraction[mask])
    tracks = float(np.isfinite(r_value) and np.isfinite(p_value) and abs(float(r_value)) >= COVERAGE_R_MIN and float(p_value) < COVERAGE_P_MAX)
    return {"valid_fraction_r": float(r_value), "valid_fraction_p": float(p_value), "coverage_tracks_time": tracks}


def _reading(n: float, p_raw: float, p_controlled: float, slope_raw: float, slope_controlled: float, coverage_tracks: float) -> str:
    if not np.isfinite(n) or n < MIN_SESSIONS_FOR_TREND:
        return "too few sessions"
    if coverage_tracks:
        return "coverage tracks time"
    raw_sig = np.isfinite(p_raw) and p_raw < 0.05 and np.isfinite(slope_raw) and slope_raw != 0.0
    controlled_sig = np.isfinite(p_controlled) and p_controlled < 0.05 and np.isfinite(slope_controlled) and slope_controlled != 0.0
    same_sign = raw_sig and controlled_sig and ((slope_raw > 0.0) == (slope_controlled > 0.0))
    if same_sign:
        return "survives CQ control"
    if raw_sig:
        return "raw only (lost after CQ control)"
    return "not significant"


def _prepare_metrics(metrics: pd.DataFrame, timezone_name: str) -> pd.DataFrame:
    frame = metrics.copy()
    if "meas_date_utc" not in frame.columns and "meas_date" in frame.columns:
        frame = enrich_metrics_with_local_time(frame, timezone_name=timezone_name)
    elif "local_date" not in frame.columns and "meas_date_utc" in frame.columns:
        frame = enrich_metrics_with_local_time(frame, timezone_name=timezone_name)
    frame = assign_wake_hours(frame, timezone_name=timezone_name)
    local = pd.to_datetime(frame["meas_date_utc"], utc=True, errors="coerce").dt.tz_convert(ZoneInfo(timezone_name)) if "meas_date_utc" in frame.columns else pd.Series(pd.NaT, index=frame.index)
    if "meas_date_utc" in frame.columns:
        frame["start_12h"] = [format_clock_12h(ts, timezone_name) if pd.notna(ts) else "" for ts in frame["meas_date_utc"]]
    else:
        frame["start_12h"] = ""
    frame["hour_frac"] = local.dt.hour + local.dt.minute / 60.0 + local.dt.second / 3600.0
    frame["hour_label"] = [hour_bucket_label(int(h)) if pd.notna(h) else "" for h in local.dt.hour]
    if "weekday" not in frame.columns:
        frame["weekday"] = local.dt.weekday
    dates = pd.to_datetime(frame["local_date"], errors="coerce") if "local_date" in frame.columns else local.dt.tz_localize(None).dt.normalize()
    frame["calendar_ord"] = dates.map(lambda d: float(d.toordinal()) if pd.notna(d) else np.nan)
    return frame


def _numeric_col(frame: pd.DataFrame, name: str) -> np.ndarray:
    if name not in frame.columns:
        return np.full(len(frame), np.nan, dtype=float)
    return pd.to_numeric(frame[name], errors="coerce").to_numpy(dtype=float)


def _trend_rows(frame: pd.DataFrame) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for _left, _right, pair_id in HOMOLOGOUS_PAIRS:
        for band in LATERALITY_BANDS:
            y_col = pair_column(pair_id, f"{band}_ln")
            if y_col not in frame.columns:
                continue
            y = _numeric_col(frame, y_col)
            cq = _numeric_col(frame, pair_column(pair_id, "cq_imbalance"))
            min_cq = _numeric_col(frame, pair_column(pair_id, "min_cq"))
            log_alpha = _numeric_col(frame, pair_column(pair_id, "log_total_alpha"))
            valid = _numeric_col(frame, pair_column(pair_id, "valid_fraction"))
            for series_id, x_col, x_unit in _SERIES:
                if x_col not in frame.columns:
                    continue
                time_x = pd.to_numeric(frame[x_col], errors="coerce").to_numpy(dtype=float)
                fit = compare_raw_and_controlled_slopes(y, time_x, cq, min_cq, log_alpha)
                coverage = _coverage_flag(time_x, valid)
                reading = _reading(fit["n"], fit["p_raw"], fit["p_controlled"], fit["slope_raw"], fit["slope_controlled"], coverage["coverage_tracks_time"])
                rows.append({
                    "series": series_id,
                    "x_unit": x_unit,
                    "pair": pair_id,
                    "band": band,
                    "metric": y_col,
                    "n": fit["n"],
                    "slope_raw": fit["slope_raw"],
                    "p_raw": fit["p_raw"],
                    "r_raw": fit["r_raw"],
                    "slope_controlled": fit["slope_controlled"],
                    "p_controlled": fit["p_controlled"],
                    "valid_fraction_r": coverage["valid_fraction_r"],
                    "valid_fraction_p": coverage["valid_fraction_p"],
                    "coverage_tracks_time": int(coverage["coverage_tracks_time"]),
                    "reading": reading,
                })
            ## END for series_id, x_col, x_unit in _SERIES...
        ## END for band in LATERALITY_BANDS...
    ## END for _left, _right, pair_id in HOMOLOGOUS_PAIRS...

    return rows


def _within_rows(frame: pd.DataFrame) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for _left, _right, pair_id in HOMOLOGOUS_PAIRS:
        early_col = pair_column(pair_id, "alpha_early")
        late_col = pair_column(pair_id, "alpha_late")
        if early_col not in frame.columns or late_col not in frame.columns:
            continue
        early = _numeric_col(frame, early_col)
        late = _numeric_col(frame, late_col)
        delta = late - early
        d_cq = _numeric_col(frame, pair_column(pair_id, "cq_imbalance_late")) - _numeric_col(frame, pair_column(pair_id, "cq_imbalance_early"))
        d_min = _numeric_col(frame, pair_column(pair_id, "min_cq_late")) - _numeric_col(frame, pair_column(pair_id, "min_cq_early"))
        d_log = _numeric_col(frame, pair_column(pair_id, "log_total_alpha_late")) - _numeric_col(frame, pair_column(pair_id, "log_total_alpha_early"))
        d_n = _numeric_col(frame, pair_column(pair_id, "n_valid_late")) - _numeric_col(frame, pair_column(pair_id, "n_valid_early"))
        both = np.isfinite(early) & np.isfinite(late)
        n = int(np.count_nonzero(both))
        if n >= 3 and float(np.std(early[both])) + float(np.std(late[both])) > 0.0:
            t_res = scipy_stats.ttest_rel(late[both], early[both], nan_policy="omit")
            p_raw = float(t_res.pvalue)
        else:
            p_raw = float("nan")
        mean_delta = float(np.mean(delta[both])) if n else float("nan")
        controlled = ols_intercept(delta, np.column_stack([d_cq, d_min, d_log]))
        coverage = _coverage_flag(d_n, delta)
        reading = _reading(float(n), p_raw, controlled["p_value"], mean_delta, controlled["intercept"], coverage["coverage_tracks_time"])
        rows.append({
            "series": "within_session",
            "x_unit": "late half minus early half",
            "pair": pair_id,
            "band": "alpha",
            "metric": pair_column(pair_id, "alpha_late_minus_early"),
            "n": float(n),
            "mean_early": float(np.mean(early[both])) if n else float("nan"),
            "mean_late": float(np.mean(late[both])) if n else float("nan"),
            "slope_raw": mean_delta,
            "p_raw": p_raw,
            "r_raw": float("nan"),
            "slope_controlled": controlled["intercept"],
            "p_controlled": controlled["p_value"],
            "valid_fraction_r": coverage["valid_fraction_r"],
            "valid_fraction_p": coverage["valid_fraction_p"],
            "coverage_tracks_time": int(coverage["coverage_tracks_time"]),
            "reading": reading,
        })
    ## END for _left, _right, pair_id in HOMOLOGOUS_PAIRS...

    return rows


def _coverage_table(frame: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for left, right, pair_id in HOMOLOGOUS_PAIRS:
        col = pair_column(pair_id, "alpha_ln")
        valid_col = pair_column(pair_id, "valid_fraction")
        if col not in frame.columns:
            continue
        values = pd.to_numeric(frame[col], errors="coerce")
        fraction = pd.to_numeric(frame[valid_col], errors="coerce") if valid_col in frame.columns else pd.Series(np.nan, index=frame.index)
        finite = np.isfinite(values.to_numpy(dtype=float))
        scored_fraction = fraction.to_numpy(dtype=float)[finite]
        rows.append({
            "pair": pair_id,
            "left": left,
            "right": right,
            "n_sessions_scored": int(np.count_nonzero(finite)),
            "median_valid_fraction": float(np.nanmedian(scored_fraction)) if scored_fraction.size else float("nan"),
            "median_alpha_ln": float(np.nanmedian(values.to_numpy(dtype=float)[finite])) if np.any(finite) else float("nan"),
        })
    ## END for left, right, pair_id in HOMOLOGOUS_PAIRS...

    return pd.DataFrame(rows)


def _plot_series(frame: pd.DataFrame, x_col: str, y_col: str, plots_dir: Path, filename: str, xlabel: str) -> Optional[Path]:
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
    ax.set_ylabel("ln(right) - ln(left)")
    ax.set_title(y_col, fontsize=9)
    ax.axhline(0.0, color="#888888", linewidth=0.8)
    ax.grid(alpha=0.3)
    fig.tight_layout()
    plots_dir.mkdir(parents=True, exist_ok=True)
    out = plots_dir / filename
    fig.savefig(out, dpi=150)
    plt.close(fig)
    return out


@register_cross_session
class LateralizationTrends(CrossSessionAnalysis):
    id = "lateralization_trends"
    version = "2"
    viz_version = "1"
    requires_session_goals = ()
    requires_feature_sets = (LATERALIZATION_FEATURE_SET,)
    default_params = {"timezone": DEFAULT_TIMEZONE, "days": 92}


    def compute(self, ctx: CohortContext) -> CohortResult:
        timezone_name = str(ctx.params.get("timezone", DEFAULT_TIMEZONE))
        empty_tables = {"sessions": pd.DataFrame(), "coverage": pd.DataFrame(), "trends": pd.DataFrame(), "within_session": pd.DataFrame(), "notes": pd.DataFrame([{"caveat": CAVEAT}])}
        metrics = ctx.metrics
        if metrics is None or metrics.empty or pair_column(PRIMARY_PAIR_ID, "alpha_ln") not in metrics.columns:
            return CohortResult(tables=empty_tables, meta={"n_sessions": 0, "caveat": CAVEAT, "primary_pair": PRIMARY_PAIR_ID})
        frame = _prepare_metrics(metrics, timezone_name)
        trends = pd.DataFrame(_trend_rows(frame))
        within = pd.DataFrame(_within_rows(frame))
        if not trends.empty and not within.empty:
            trends = pd.concat([trends, within], ignore_index=True)
        elif trends.empty and not within.empty:
            trends = within
        coverage = _coverage_table(frame)
        occipital = coverage.loc[coverage["pair"] == "occipital_o1o2"] if not coverage.empty else pd.DataFrame()
        occipital_n = int(occipital.iloc[0]["n_sessions_scored"]) if not occipital.empty else 0
        meta = {
            "n_sessions": int(len(frame)),
            "caveat": CAVEAT,
            "primary_pair": PRIMARY_PAIR_ID,
            "occipital_n": occipital_n,
            "occipital_note": "Occipital O1/O2 coverage is thin; treat that pair as descriptive." if occipital_n < MIN_SESSIONS_FOR_TREND else "",
        }
        return CohortResult(tables={"sessions": frame, "coverage": coverage, "trends": trends, "within_session": within, "notes": pd.DataFrame([{"caveat": CAVEAT, "occipital_note": meta["occipital_note"]}])}, meta=meta)


    def render_figures(self, result: CohortResult, *, out_dir: Path, params: Mapping[str, Any]) -> List[Path]:
        frame = result.tables.get("sessions")
        if frame is None or frame.empty:
            return []
        plots_dir = Path(out_dir) / "plots"
        written: List[Path] = []
        for _left, _right, pair_id in HOMOLOGOUS_PAIRS:
            y_col = pair_column(pair_id, "alpha_ln")
            for x_col, filename, xlabel in (
                ("hour_frac", f"hour_{pair_id}_alpha.png", "local hour"),
                ("weekday", f"weekday_{pair_id}_alpha.png", "weekday (Mon=0)"),
                ("calendar_ord", f"calendar_{pair_id}_alpha.png", "calendar day"),
                ("hours_since_wake_period_start", f"wake_{pair_id}_alpha.png", "hours since wake-period start"),
            ):
                path = _plot_series(frame, x_col, y_col, plots_dir, filename, xlabel)
                if path is not None:
                    written.append(path)
            ## END for x_col, filename, xlabel in (...
        ## END for _left, _right, pair_id in HOMOLOGOUS_PAIRS...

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
            ax.set_xticklabels(within["pair"].tolist(), rotation=30, ha="right")
            ax.axhline(0.0, color="#888888", linewidth=0.8)
            ax.set_ylabel("ln(right alpha) - ln(left alpha)")
            ax.set_title("Within-session early vs late alpha laterality")
            ax.legend(frameon=False)
            fig.tight_layout()
            plots_dir.mkdir(parents=True, exist_ok=True)
            out = plots_dir / "within_session_alpha.png"
            fig.savefig(out, dpi=150)
            plt.close(fig)
            written.append(out)
        return written


    def build_interactive(self, result: CohortResult, *, params: Mapping[str, Any]):
        import panel as pn

        pn.extension()
        trends = result.tables.get("trends", pd.DataFrame())
        coverage = result.tables.get("coverage", pd.DataFrame())
        alpha = trends.loc[trends["band"] == "alpha"] if not trends.empty and "band" in trends.columns else trends
        widgets = [pn.pane.Markdown(f"# EEG L/R laterality\n\n{CAVEAT}")]
        note = ""
        notes = result.tables.get("notes")
        if notes is not None and not notes.empty and "occipital_note" in notes.columns:
            note = str(notes.iloc[0]["occipital_note"] or "")
        if note:
            widgets.append(pn.pane.Markdown(note))
        widgets.append(pn.pane.Markdown("## Coverage"))
        widgets.append(panel_dataframe(coverage if coverage is not None else pd.DataFrame()))
        widgets.append(pn.pane.Markdown("## Alpha trends"))
        widgets.append(panel_dataframe(alpha if alpha is not None else pd.DataFrame(), height=420))
        return pn.Column(*widgets, sizing_mode="stretch_width")


__all__ = ["CAVEAT", "LateralizationTrends", "assign_wake_hours", "format_clock_12h", "hour_bucket_label"]
