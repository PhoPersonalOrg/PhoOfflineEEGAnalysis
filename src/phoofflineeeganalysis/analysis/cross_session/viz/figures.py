"""Matplotlib Agg figure helpers for cohort analyses."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Sequence, Union

import numpy as np
import pandas as pd


def paired_line_pngs(pairs_df: pd.DataFrame, stats_df: pd.DataFrame, output_dir: Union[str, Path], *, left_col: str = "monday_value", right_col: str = "tuesday_value", left_label: str = "Monday", right_label: str = "Tuesday", date_col: str = "monday_date", filename_prefix: str = "paired_") -> List[Path]:
    """One Matplotlib PNG per metric with paired lines."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    output_dir = Path(output_dir)
    plots_dir = output_dir / "plots" if output_dir.name != "plots" else output_dir
    plots_dir.mkdir(parents=True, exist_ok=True)
    written: List[Path] = []
    if pairs_df is None or pairs_df.empty or "metric" not in pairs_df.columns:
        return written
    stats_by_metric = stats_df.set_index("metric") if stats_df is not None and not stats_df.empty and "metric" in stats_df.columns else None
    for metric, metric_df in pairs_df.groupby("metric", sort=True):
        metric_df = metric_df.sort_values(date_col).reset_index(drop=True) if date_col in metric_df.columns else metric_df.reset_index(drop=True)
        fig, ax = plt.subplots(figsize=(6.0, 4.0))
        n_pairs = len(metric_df)
        for _, pair_row in metric_df.iterrows():
            ax.plot([0, 1], [pair_row[left_col], pair_row[right_col]], marker="o", color="#4878a8", alpha=0.65, linewidth=1.2)
            if date_col in pair_row.index:
                ax.annotate(str(pair_row[date_col]), xy=(0, pair_row[left_col]), xytext=(-6, 0), textcoords="offset points", ha="right", va="center", fontsize=6, color="#555555")
        ## END for _, pair_row in metric_df.iterrows()...

        ax.set_xticks([0, 1])
        ax.set_xticklabels([left_label, right_label])
        ax.set_xlim(-0.6, 1.4)
        ax.set_ylabel(str(metric))
        title = f"{metric} ({right_label} − {left_label}), n_pairs={n_pairs}"
        if stats_by_metric is not None and metric in stats_by_metric.index:
            stat_row = stats_by_metric.loc[metric]
            mean_diff = stat_row.get("mean_difference", np.nan)
            t_p = stat_row.get("t_p_value", np.nan)
            title += f"\nmean Δ={mean_diff:.4g}, t p={t_p:.3g}"
        ax.set_title(title, fontsize=9)
        ax.grid(axis="y", alpha=0.3)
        fig.tight_layout()
        png_path = plots_dir / f"{filename_prefix}{metric}.png"
        fig.savefig(png_path, dpi=150)
        plt.close(fig)
        written.append(png_path)
    ## END for metric, metric_df in pairs_df.groupby("metric", sort=True)...

    return written


def savefig_metric_trend(daily_df: pd.DataFrame, metric: str, plots_dir: Union[str, Path], *, x_col: str = "weekday", x_labels: Optional[Sequence[str]] = None) -> Optional[Path]:
    """Simple mean-by-x metric trend PNG."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plots_dir = Path(plots_dir)
    plots_dir.mkdir(parents=True, exist_ok=True)
    if daily_df is None or daily_df.empty or metric not in daily_df.columns:
        return None
    fig, ax = plt.subplots(figsize=(6.5, 4.0))
    if x_col in daily_df.columns:
        grouped = daily_df.groupby(x_col, as_index=False)[metric].mean()
        ax.plot(grouped[x_col], grouped[metric], marker="o", color="#4878a8")
        if x_labels is not None:
            ax.set_xticks(list(range(len(x_labels))))
            ax.set_xticklabels(list(x_labels))
    else:
        ax.plot(daily_df[metric].to_numpy(), marker="o", color="#4878a8")
    ax.set_ylabel(metric)
    ax.set_title(metric, fontsize=9)
    ax.grid(axis="y", alpha=0.3)
    fig.tight_layout()
    out = plots_dir / f"trend_{metric}.png"
    fig.savefig(out, dpi=150)
    plt.close(fig)
    return out


def early_late_paired_pngs(splits_df: pd.DataFrame, agg_df: pd.DataFrame, plots_dir: Union[str, Path], metrics: Sequence[str]) -> List[Path]:
    """First-of-day early vs late paired lines (from within-day analysis)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plots_dir = Path(plots_dir)
    plots_dir.mkdir(parents=True, exist_ok=True)
    written: List[Path] = []
    if splits_df is None or splits_df.empty:
        return written
    first_splits = splits_df.loc[splits_df["is_first_of_day"]].copy() if "is_first_of_day" in splits_df.columns else splits_df
    for metric in metrics:
        mdf = first_splits.loc[first_splits["metric"] == metric].sort_values("local_date") if "local_date" in first_splits.columns else first_splits.loc[first_splits["metric"] == metric]
        if mdf.empty:
            continue
        fig, ax = plt.subplots(figsize=(6.5, 4.2))
        for _, r in mdf.iterrows():
            ax.plot([0, 1], [r["early_0_30min"], r["late_after_30min"]], marker="o", color="#4878a8", alpha=0.55, linewidth=1.2)
            if "local_date" in r.index:
                ax.annotate(str(r["local_date"])[5:], xy=(0, r["early_0_30min"]), xytext=(-4, 0), textcoords="offset points", ha="right", va="center", fontsize=6, color="#555555")
        ## END for _, r in mdf.iterrows()...

        ax.set_xticks([0, 1])
        ax.set_xticklabels(["0–30 min", "After 30 min"])
        ax.set_xlim(-0.55, 1.35)
        title = f"First-of-day {metric}"
        if agg_df is not None and not agg_df.empty:
            stat = agg_df.loc[agg_df["metric"] == metric]
            if not stat.empty:
                title += f"\nmean Δ={stat.iloc[0]['mean_abs_change']:.4g}, mean rel={stat.iloc[0]['mean_rel_change']:.3f}, p={stat.iloc[0]['t_p_value']:.3g}"
        ax.set_title(title, fontsize=9)
        ax.set_ylabel(metric)
        ax.grid(axis="y", alpha=0.3)
        fig.tight_layout()
        out = plots_dir / f"first_session_early_late_{metric}.png"
        fig.savefig(out, dpi=150)
        plt.close(fig)
        written.append(out)
    ## END for metric in metrics...

    return written


def day_course_pngs(course_df: pd.DataFrame, plots_dir: Union[str, Path], metrics: Sequence[str]) -> List[Path]:
    """Within-day session-order course plots for multi-session days."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plots_dir = Path(plots_dir)
    plots_dir.mkdir(parents=True, exist_ok=True)
    written: List[Path] = []
    if course_df is None or course_df.empty:
        return written
    multi = course_df.loc[course_df["n_sessions_day"] >= 2] if "n_sessions_day" in course_df.columns else course_df
    for metric in metrics:
        mdf = multi.loc[multi["metric"] == metric]
        if mdf.empty:
            continue
        fig, ax = plt.subplots(figsize=(7.0, 4.2))
        for local_date, g in mdf.groupby("local_date"):
            g = g.sort_values("session_ord")
            ax.plot(g["session_ord"], g["value"], marker="o", alpha=0.6, linewidth=1.2, label=str(local_date)[5:])
        ## END for local_date, g in mdf.groupby("local_date")...

        ax.set_xlabel("Session order within day (0=first)")
        ax.set_ylabel(metric)
        ax.set_title(f"Within-day session course: {metric}", fontsize=9)
        ax.grid(axis="y", alpha=0.3)
        if mdf["local_date"].nunique() <= 12:
            ax.legend(fontsize=6, ncol=2)
        fig.tight_layout()
        out = plots_dir / f"day_course_{metric}.png"
        fig.savefig(out, dpi=150)
        plt.close(fig)
        written.append(out)
    ## END for metric in metrics...

    return written


__all__ = [
    "paired_line_pngs",
    "savefig_metric_trend",
    "early_late_paired_pngs",
    "day_course_pngs",
]
