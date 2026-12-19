"""Within-day early vs late (first 30 min) and session-course analysis from spectrogram NPZs."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Mapping

import numpy as np
import pandas as pd
from scipy import stats as scipy_stats

from phoofflineeeganalysis.analysis.cross_session.metrics import FOCUS_METRICS, metrics_from_Sxx_slice, safe_div
from phoofflineeeganalysis.analysis.cross_session.protocol import DEFAULT_TIMEZONE, CohortContext, CohortResult, CrossSessionAnalysis, SessionRef
from phoofflineeeganalysis.analysis.cross_session.registry import register_cross_session
from phoofflineeeganalysis.analysis.cross_session.viz.figures import day_course_pngs, early_late_paired_pngs

EARLY_END_S = 30 * 60.0
MIN_SESSION_S_FOR_SPLIT = 45 * 60.0


@register_cross_session
class WithinDayEarlyLate(CrossSessionAnalysis):
    id = "within_day_early_late"
    version = "1"
    viz_version = "1"
    requires_session_goals = ()  # uses on-disk spectrogram NPZs via ArtifactAccessor
    requires_feature_sets = ()
    requires_artifacts = ("spectrogram_npz",)
    default_params = {
        "timezone": DEFAULT_TIMEZONE,
        "days": 92,
        "focus_metrics": FOCUS_METRICS,
        "early_end_s": EARLY_END_S,
        "min_session_s_for_split": MIN_SESSION_S_FOR_SPLIT,
    }


    def compute(self, ctx: CohortContext) -> CohortResult:
        early_end = float(ctx.params.get("early_end_s", EARLY_END_S))
        min_split = float(ctx.params.get("min_session_s_for_split", MIN_SESSION_S_FOR_SPLIT))
        focus = list(ctx.params.get("focus_metrics") or FOCUS_METRICS)

        # Prefer NPZ index filtered by date window when sessions lack catalog paths
        sessions = list(ctx.sessions)
        if not sessions:
            # Fall back to spectrogram index as pseudo-sessions
            index = ctx.artifacts.index_spectrograms()
            for row in index:
                local_date = row["local_date"]
                if ctx.spec.start_local is not None and local_date < ctx.spec.start_local.strftime("%Y-%m-%d"):
                    continue
                if ctx.spec.end_local is not None and local_date > ctx.spec.end_local.strftime("%Y-%m-%d"):
                    continue
                sessions.append(SessionRef(xdf_path=Path(row["npz_path"]), xdf_filename=Path(row["npz_path"]).name, local_date=local_date, weekday=int(row["weekday"]), weekday_name=str(row["weekday_name"])))
            ## END for row in index...

        # Group by local_date for session_ord
        by_date: Dict[str, List[SessionRef]] = {}
        for s in sessions:
            by_date.setdefault(s.local_date or "", []).append(s)
        ## END for s in sessions...

        for d in by_date:
            by_date[d] = sorted(by_date[d], key=lambda r: (r.recording_datetime_utc or r.xdf_filename))
        ## END for d in by_date...

        split_rows: List[Dict[str, Any]] = []
        course_rows: List[Dict[str, Any]] = []
        drop_events: List[Dict[str, Any]] = []

        flat_sessions: List[SessionRef] = []
        for d in sorted(by_date.keys()):
            flat_sessions.extend(by_date[d])
        ## END for d in sorted(by_date.keys())...

        # Stream NPZs one at a time
        loaded_by_path: Dict[str, Dict[str, Any]] = {}
        for session, payload in ctx.artifacts.iter_spectrogram_sessions(flat_sessions, mmap=True):
            key = str(getattr(session, "xdf_path", session))
            loaded_by_path[key] = payload
            # Process immediately then drop reference later
            local_date = session.local_date if isinstance(session, SessionRef) else ""
            day_list = by_date.get(local_date) or []
            try:
                sess_i = day_list.index(session) if isinstance(session, SessionRef) else 0
            except ValueError:
                sess_i = 0
            Sxx = payload["Sxx"]
            freqs = payload["freqs"]
            times = payload["times"]
            if times.size < 5:
                continue
            t0 = float(times[0])
            t_rel = times - t0
            duration = float(t_rel[-1])
            overall = metrics_from_Sxx_slice(Sxx, freqs)
            overall.update({
                "local_date": local_date,
                "session_ord": sess_i,
                "is_first_of_day": sess_i == 0,
                "meas_date_local": getattr(session, "recording_datetime_utc", "") or "",
                "weekday_name": getattr(session, "weekday_name", ""),
                "duration_s": duration,
                "npz_path": str(payload.get("npz_path") or ""),
            })
            for metric in focus:
                course_rows.append({
                    "local_date": local_date,
                    "session_ord": sess_i,
                    "n_sessions_day": len(day_list),
                    "meas_date_local": overall["meas_date_local"],
                    "weekday_name": overall["weekday_name"],
                    "duration_s": duration,
                    "metric": metric,
                    "value": overall.get(metric, float("nan")),
                })
            ## END for metric in focus...

            if duration >= min_split:
                early_mask = t_rel <= early_end
                late_mask = t_rel > early_end
                if np.sum(early_mask) >= 3 and np.sum(late_mask) >= 3:
                    early = metrics_from_Sxx_slice(Sxx[:, :, early_mask], freqs)
                    late = metrics_from_Sxx_slice(Sxx[:, :, late_mask], freqs)
                    for metric in focus:
                        ev, lv = early.get(metric, float("nan")), late.get(metric, float("nan"))
                        rel_change = safe_div(lv - ev, abs(ev)) if np.isfinite(ev) else float("nan")
                        split_rows.append({
                            "local_date": local_date,
                            "session_ord": sess_i,
                            "is_first_of_day": sess_i == 0,
                            "meas_date_local": overall["meas_date_local"],
                            "weekday_name": overall["weekday_name"],
                            "duration_s": duration,
                            "metric": metric,
                            "early_0_30min": ev,
                            "late_after_30min": lv,
                            "abs_change": lv - ev if np.isfinite(ev) and np.isfinite(lv) else float("nan"),
                            "rel_change": rel_change,
                        })
                    ## END for metric in focus...

                    if sess_i == 0:
                        for metric, direction in [("alpha_rel", "drop"), ("alpha_theta_ratio", "drop"), ("total_power_1.0_to_40.0_hz", "drop"), ("theta_rel", "rise"), ("beta_alpha_ratio", "rise")]:
                            ev, lv = early.get(metric, float("nan")), late.get(metric, float("nan"))
                            if not (np.isfinite(ev) and np.isfinite(lv) and abs(ev) > 1e-12):
                                continue
                            rel = (lv - ev) / abs(ev)
                            is_stark = (direction == "drop" and rel <= -0.25) or (direction == "rise" and rel >= 0.25)
                            if is_stark:
                                drop_events.append({
                                    "local_date": local_date,
                                    "meas_date_local": overall["meas_date_local"],
                                    "weekday_name": overall["weekday_name"],
                                    "metric": metric,
                                    "direction": direction,
                                    "early": ev,
                                    "late": lv,
                                    "rel_change": rel,
                                    "duration_s": duration,
                                })
                        ## END for metric, direction in ...

            # Drop heavy payload reference for this session
            loaded_by_path.pop(key, None)
            del Sxx, payload
        ## END for session, payload in ctx.artifacts.iter_spectrogram_sessions...

        splits_df = pd.DataFrame(split_rows)
        course_df = pd.DataFrame(course_rows)
        drops_df = pd.DataFrame(drop_events)

        first_splits = splits_df.loc[splits_df["is_first_of_day"]].copy() if not splits_df.empty and "is_first_of_day" in splits_df.columns else splits_df
        agg_rows = []
        if first_splits is not None and not first_splits.empty:
            for metric, mdf in first_splits.groupby("metric"):
                diffs = mdf["abs_change"].to_numpy(dtype=float)
                rels = mdf["rel_change"].to_numpy(dtype=float)
                diffs = diffs[np.isfinite(diffs)]
                rels = rels[np.isfinite(rels)]
                row = {
                    "metric": metric,
                    "n_first_sessions": int(len(mdf)),
                    "mean_abs_change": float(np.mean(diffs)) if diffs.size else np.nan,
                    "median_abs_change": float(np.median(diffs)) if diffs.size else np.nan,
                    "mean_rel_change": float(np.mean(rels)) if rels.size else np.nan,
                    "median_rel_change": float(np.median(rels)) if rels.size else np.nan,
                    "pct_drop_ge_25pct": float(np.mean(rels <= -0.25) * 100) if rels.size else np.nan,
                    "pct_rise_ge_25pct": float(np.mean(rels >= 0.25) * 100) if rels.size else np.nan,
                    "t_p_value": np.nan,
                }
                if diffs.size >= 2 and np.std(diffs) > 0:
                    row["t_p_value"] = float(scipy_stats.ttest_1samp(diffs, 0.0).pvalue)
                agg_rows.append(row)
            ## END for metric, mdf in first_splits.groupby("metric")...

        agg_df = pd.DataFrame(agg_rows).sort_values("t_p_value", kind="stable") if agg_rows else pd.DataFrame()
        return CohortResult(
            tables={
                "early_vs_late_splits": splits_df,
                "within_day_session_course": course_df,
                "stark_early_late_events": drops_df,
                "first_session_early_vs_late_stats": agg_df,
            },
            meta={"n_sessions_seen": len(flat_sessions), "n_splits": len(splits_df), "n_stark": len(drops_df)},
        )


    def render_figures(self, result: CohortResult, *, out_dir: Path, params: Mapping[str, Any]) -> List[Path]:
        plots_dir = Path(out_dir) / "plots"
        plots_dir.mkdir(parents=True, exist_ok=True)
        focus = list(params.get("focus_metrics") or FOCUS_METRICS)
        splits = result.tables.get("early_vs_late_splits", pd.DataFrame())
        agg = result.tables.get("first_session_early_vs_late_stats", pd.DataFrame())
        course = result.tables.get("within_day_session_course", pd.DataFrame())
        paths: List[Path] = []
        paths.extend(early_late_paired_pngs(splits, agg, plots_dir, focus))
        paths.extend(day_course_pngs(course, plots_dir, ["alpha_rel", "theta_rel", "beta_alpha_ratio", "total_power_1.0_to_40.0_hz"]))
        return paths


    def build_interactive(self, result: CohortResult, *, params: Mapping[str, Any]):
        import panel as pn

        from phoofflineeeganalysis.analysis.cross_session.viz.interactive import panel_dataframe

        pn.extension()
        widgets = [pn.pane.Markdown("# Within-day early vs late")]
        stats = result.tables.get("first_session_early_vs_late_stats", pd.DataFrame())
        drops = result.tables.get("stark_early_late_events", pd.DataFrame())
        if not stats.empty:
            widgets.append(pn.pane.Markdown("## First-session early vs late stats"))
            widgets.append(panel_dataframe(stats))
        if not drops.empty:
            widgets.append(pn.pane.Markdown("## Stark |rel_change|≥25% events"))
            widgets.append(panel_dataframe(drops))
        return pn.Column(*widgets, sizing_mode="stretch_width")


__all__ = ["WithinDayEarlyLate"]
