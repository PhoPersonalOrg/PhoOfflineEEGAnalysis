"""Monday vs next-day Tuesday paired comparison (compute + co-located viz)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, List, Mapping, Optional

from phoofflineeeganalysis.analysis.cross_session.metrics import FOCUS_METRICS, aggregate_daily_metrics, enrich_metrics_with_local_time
from phoofflineeeganalysis.analysis.cross_session.protocol import DEFAULT_TIMEZONE, CohortContext, CohortResult, CrossSessionAnalysis
from phoofflineeeganalysis.analysis.cross_session.registry import register_cross_session
from phoofflineeeganalysis.analysis.cross_session.viz.figures import paired_line_pngs
from phoofflineeeganalysis.analysis.cross_session.viz.interactive import monday_tuesday_panel
from phoofflineeeganalysis.analysis.cross_session.viz.qt_base import CohortResultViewerBase
from phoofflineeeganalysis.analysis.weekday_pair_comparison import MondayTuesdayComparison


@register_cross_session
class MondayTuesdayPair(CrossSessionAnalysis):
    id = "monday_tuesday_pair"
    version = "1"
    viz_version = "1"
    requires_session_goals = ()  # scalars from feature store / summary CSV backfill
    requires_feature_sets = ("session_summary_v1",)
    default_params = {"timezone": DEFAULT_TIMEZONE, "days": 120, "focus_metrics": FOCUS_METRICS}


    def compute(self, ctx: CohortContext) -> CohortResult:
        metrics = ctx.metrics
        if metrics is None or metrics.empty:
            return CohortResult(tables={"daily": metrics, "pairs": metrics, "stats": metrics, "unpaired": metrics}, meta={"n_pairs": 0})
        if "local_date" not in metrics.columns:
            metrics = enrich_metrics_with_local_time(metrics, timezone_name=ctx.params.get("timezone", DEFAULT_TIMEZONE))
        daily = aggregate_daily_metrics(metrics)
        pairs_df, unpaired_df = MondayTuesdayComparison.build_monday_tuesday_pairs(daily)
        stats_df = MondayTuesdayComparison.compute_paired_statistics(pairs_df)
        focus = set(ctx.params.get("focus_metrics") or FOCUS_METRICS)
        if focus and not pairs_df.empty and "metric" in pairs_df.columns:
            pairs_df = pairs_df.loc[pairs_df["metric"].isin(focus)].copy()
            stats_df = stats_df.loc[stats_df["metric"].isin(focus)].copy() if not stats_df.empty else stats_df
        n_pairs = int(pairs_df["monday_date"].nunique()) if not pairs_df.empty else 0
        return CohortResult(tables={"daily": daily, "pairs": pairs_df, "stats": stats_df, "unpaired": unpaired_df}, meta={"n_pairs": n_pairs, "n_sessions": len(metrics)})


    def render_figures(self, result: CohortResult, *, out_dir: Path, params: Mapping[str, Any]) -> List[Path]:
        pairs = result.tables.get("pairs")
        stats = result.tables.get("stats")
        if pairs is None or pairs.empty:
            return []
        return paired_line_pngs(pairs, stats if stats is not None else pairs.iloc[0:0], out_dir)


    def build_interactive(self, result: CohortResult, *, params: Mapping[str, Any]) -> Any:
        return monday_tuesday_panel(result.tables, timezone_name=str(params.get("timezone", DEFAULT_TIMEZONE)))


    def viewer_class(self) -> Optional[type]:
        return MondayTuesdayPairViewer


class MondayTuesdayPairViewer(CohortResultViewerBase):
    analysis_id = "monday_tuesday_pair"
    display_name = "Monday vs Tuesday"


    def refresh(self) -> None:
        if self._result is None:
            self._placeholder.setText("No cohort result loaded")
            return
        stats = (self._result.tables or {}).get("stats")
        n = 0 if stats is None or stats.empty else len(stats)
        meta = self._result.meta or {}
        self._placeholder.setText(f"Monday vs Tuesday — {meta.get('n_pairs', '?')} week-pairs, {n} metric stat row(s)")


__all__ = ["MondayTuesdayPair", "MondayTuesdayPairViewer"]
