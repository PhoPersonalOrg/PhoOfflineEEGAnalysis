"""Panel / HoloViews interactive report helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional, Union

import pandas as pd


def panel_dataframe(df: pd.DataFrame, *, height: Optional[int] = None) -> Any:
    import panel as pn

    pn.extension()
    h = height if height is not None else min(40 + 28 * max(len(df), 1), 420)
    return pn.widgets.DataFrame(df, autosize_mode="fit_columns", height=h)


def save_panel_html(layout: Any, path: Union[str, Path], *, title: str = "Cross-session report") -> Path:
    import panel as pn

    pn.extension()
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    layout.save(out, embed=True, title=title)
    return out


def monday_tuesday_panel(tables: dict, *, timezone_name: str = "America/Los_Angeles", source_note: str = "") -> Any:
    """Rebuild the interactive Mon/Tue report from cohort tables."""
    import holoviews as hv
    import panel as pn

    hv.extension("bokeh", logo=False)
    pn.extension()

    daily_df = tables.get("daily", pd.DataFrame())
    pairs_df = tables.get("pairs", pd.DataFrame())
    stats_df = tables.get("stats", pd.DataFrame())
    unpaired_df = tables.get("unpaired", pd.DataFrame())

    widgets = []
    n_pairs = int(pairs_df["monday_date"].nunique()) if not pairs_df.empty and "monday_date" in pairs_df.columns else 0
    widgets.append(pn.pane.Markdown(f"# Monday vs Tuesday EEG comparison\nWeekdays assigned in **{timezone_name}**. {source_note}\n\n**{n_pairs} week-pairs** — interpret p-values cautiously with small n."))
    if not stats_df.empty:
        widgets.append(pn.pane.Markdown("## Paired statistics (Tuesday − Monday)"))
        widgets.append(panel_dataframe(stats_df))
    if not pairs_df.empty:
        widgets.append(pn.pane.Markdown("## Paired lines per metric"))
        for metric, metric_df in pairs_df.groupby("metric", sort=True):
            metric_df = metric_df.sort_values("monday_date").reset_index(drop=True)
            segments = []
            for _, pair_row in metric_df.iterrows():
                label = f"{pair_row['monday_date']} → {pair_row['tuesday_date']}"
                segments.append(hv.Curve(([0, 1], [pair_row["monday_value"], pair_row["tuesday_value"]]), label=label).opts(color="#4878a8", alpha=0.6, line_width=1.5))
            ## END for _, pair_row in metric_df.iterrows()...

            points = hv.Points(metric_df.melt(id_vars=["monday_date"], value_vars=["monday_value", "tuesday_value"], var_name="day", value_name="value").assign(weekday_idx=lambda d: d["day"].map({"monday_value": 0, "tuesday_value": 1})), kdims=["weekday_idx", "value"]).opts(size=6, color="#c44e52", tools=["hover"])
            overlay = hv.Overlay(segments) * points
            overlay = overlay.opts(title=f"{metric}: Monday → Tuesday", xlabel="", ylabel=metric, width=560, height=300, xticks=[(0, "Monday"), (1, "Tuesday")], xlim=(-0.35, 1.35), show_legend=False, toolbar="above")
            widgets.append(pn.pane.HoloViews(overlay, sizing_mode="stretch_width"))
        ## END for metric, metric_df in pairs_df.groupby("metric", sort=True)...

    if not unpaired_df.empty:
        widgets.append(pn.pane.Markdown("## Unpaired Mondays (no following-Tuesday data)"))
        widgets.append(panel_dataframe(unpaired_df, height=min(40 + 28 * len(unpaired_df), 260)))
    if not daily_df.empty:
        widgets.append(pn.pane.Markdown("## Daily aggregates (duration-weighted)"))
        widgets.append(panel_dataframe(daily_df, height=420))
    return pn.Column(*widgets, sizing_mode="stretch_width")


__all__ = [
    "panel_dataframe",
    "save_panel_html",
    "monday_tuesday_panel",
]
