"""Weekday (Mon→Fri) linear trend analysis over daily aggregates."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Mapping

import numpy as np
import pandas as pd
from scipy import stats as scipy_stats

from phoofflineeeganalysis.analysis.cross_session.metrics import DAILY_NON_METRIC_COLUMNS, FOCUS_METRICS, aggregate_daily_metrics, enrich_metrics_with_local_time, metric_columns
from phoofflineeeganalysis.analysis.cross_session.protocol import DEFAULT_TIMEZONE, CohortContext, CohortResult, CrossSessionAnalysis
from phoofflineeeganalysis.analysis.cross_session.registry import register_cross_session
from phoofflineeeganalysis.analysis.cross_session.viz.figures import savefig_metric_trend
from phoofflineeeganalysis.analysis.cross_session.viz.interactive import panel_dataframe


@register_cross_session
class WeekdayLinearTrend(CrossSessionAnalysis):
    id = "weekday_linear_trend"
    version = "1"
    viz_version = "1"
    requires_session_goals = ()
    requires_feature_sets = ("session_summary_v1",)
    default_params = {"timezone": DEFAULT_TIMEZONE, "days": 92, "focus_metrics": FOCUS_METRICS}


    def compute(self, ctx: CohortContext) -> CohortResult:
        metrics = ctx.metrics
        if metrics is None or metrics.empty:
            empty = pd.DataFrame()
            return CohortResult(tables={"daily": empty, "weekday_means": empty, "trends": empty}, meta={"n_sessions": 0})
        if "local_date" not in metrics.columns:
            metrics = enrich_metrics_with_local_time(metrics, timezone_name=ctx.params.get("timezone", DEFAULT_TIMEZONE))
        # Optional date window from spec
        if ctx.spec.start_local is not None or ctx.spec.end_local is not None:
            metrics = metrics.copy()
            metrics["local_date_dt"] = pd.to_datetime(metrics["local_date"])
            mask = pd.Series([True] * len(metrics), index=metrics.index)
            if ctx.spec.start_local is not None:
                mask &= metrics["local_date_dt"].dt.date >= ctx.spec.start_local
            if ctx.spec.end_local is not None:
                mask &= metrics["local_date_dt"].dt.date <= ctx.spec.end_local
            metrics = metrics.loc[mask].copy()
        daily = aggregate_daily_metrics(metrics)
        weekday = daily.loc[daily["weekday"].between(0, 4)].copy() if not daily.empty else daily
        metric_cols = [c for c in weekday.columns if c not in DAILY_NON_METRIC_COLUMNS and pd.api.types.is_numeric_dtype(weekday[c])] if not weekday.empty else []

        agg_kwargs: Dict[str, Any] = {"n_days": ("local_date", "count"), "total_duration_s": ("total_duration_s", "sum")}
        for m in metric_cols:
            agg_kwargs[m] = (m, "mean")
        ## END for m in metric_cols...

        if weekday.empty:
            weekday_means = pd.DataFrame()
        else:
            weekday_means = weekday.groupby("weekday", as_index=False).agg(**agg_kwargs)
            weekday_means["weekday_name"] = weekday_means["weekday"].map({0: "Monday", 1: "Tuesday", 2: "Wednesday", 3: "Thursday", 4: "Friday"})

        trend_rows = []
        for metric in metric_cols:
            x = weekday["weekday"].to_numpy(dtype=float)
            y = weekday[metric].to_numpy(dtype=float)
            valid = np.isfinite(x) & np.isfinite(y)
            x, y = x[valid], y[valid]
            row = {"metric": metric, "n_days": int(y.size), "slope_per_weekday": np.nan, "r_value": np.nan, "p_value": np.nan, "fri_minus_mon": np.nan}
            if y.size >= 3 and np.std(x) > 0 and np.std(y) > 0:
                slope, _i, r, p, _se = scipy_stats.linregress(x, y)
                row.update({"slope_per_weekday": float(slope), "r_value": float(r), "p_value": float(p)})
            mon = weekday.loc[weekday["weekday"] == 0, metric].to_numpy(dtype=float) if not weekday.empty else np.array([])
            fri = weekday.loc[weekday["weekday"] == 4, metric].to_numpy(dtype=float) if not weekday.empty else np.array([])
            mon, fri = mon[np.isfinite(mon)], fri[np.isfinite(fri)]
            if mon.size and fri.size:
                row["fri_minus_mon"] = float(np.mean(fri) - np.mean(mon))
            trend_rows.append(row)
        ## END for metric in metric_cols...

        trends = pd.DataFrame(trend_rows).sort_values("p_value", kind="stable") if trend_rows else pd.DataFrame()
        return CohortResult(tables={"daily": weekday, "weekday_means": weekday_means, "trends": trends}, meta={"n_sessions": len(metrics), "n_weekdays": len(weekday)})


    def render_figures(self, result: CohortResult, *, out_dir: Path, params: Mapping[str, Any]) -> List[Path]:
        daily = result.tables.get("daily")
        if daily is None or daily.empty:
            return []
        plots_dir = Path(out_dir) / "plots"
        plots_dir.mkdir(parents=True, exist_ok=True)
        focus = list(params.get("focus_metrics") or FOCUS_METRICS)
        paths: List[Path] = []
        labels = ["Mon", "Tue", "Wed", "Thu", "Fri"]
        for metric in focus:
            if metric not in daily.columns:
                continue
            p = savefig_metric_trend(daily, metric, plots_dir, x_col="weekday", x_labels=labels)
            if p is not None:
                paths.append(p)
        ## END for metric in focus...

        return paths


    def build_interactive(self, result: CohortResult, *, params: Mapping[str, Any]):
        import panel as pn

        pn.extension()
        trends = result.tables.get("trends", pd.DataFrame())
        means = result.tables.get("weekday_means", pd.DataFrame())
        focus = set(params.get("focus_metrics") or FOCUS_METRICS)
        widgets = [pn.pane.Markdown("# Weekday linear trends (Mon→Fri)")]
        if not trends.empty:
            show = trends.loc[trends["metric"].isin(focus)] if focus else trends
            widgets.append(pn.pane.Markdown("## Focus metrics"))
            widgets.append(panel_dataframe(show if not show.empty else trends))
        if not means.empty:
            widgets.append(pn.pane.Markdown("## Weekday means"))
            widgets.append(panel_dataframe(means, height=320))
        return pn.Column(*widgets, sizing_mode="stretch_width")


__all__ = ["WeekdayLinearTrend"]
