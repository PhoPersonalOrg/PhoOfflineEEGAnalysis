"""Mon→Fri weekday trends + within-day early-vs-late analysis via CohortRunner.

Usage:
    uv run --frozen python run_monday_friday_within_day_analysis.py
    uv run --frozen python run_monday_friday_within_day_analysis.py --skip-ensure --days 92 --no-html
"""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path

from main_analyze_run import outputs_root_folder
from phoofflineeeganalysis.analysis.cross_session import CohortRunner
from phoofflineeeganalysis.analysis.cross_session.protocol import DEFAULT_TIMEZONE


def main() -> None:
	parser = argparse.ArgumentParser(description="Mon→Fri weekday trends + within-day early-vs-late analysis")
	parser.add_argument("--days", type=int, default=92, help="Analysis window length in local days ending today")
	parser.add_argument("--timezone", default=DEFAULT_TIMEZONE, help="IANA timezone for local-date assignment")
	parser.add_argument("--chunk-size", type=int, default=3, help="Ensure-compute batch size when session goals are missing")
	parser.add_argument("--skip-ensure", action="store_true", help="Skip ensuring missing/stale session goals")
	parser.add_argument("--no-pngs", action="store_true", help="Skip Matplotlib PNG exports")
	parser.add_argument("--no-html", action="store_true", help="Skip interactive HTML report export")
	parser.add_argument("--refresh-viz", action="store_true", help="Force re-render of figures/HTML from cached tables")
	args = parser.parse_args()

	runner = CohortRunner(outputs_root=outputs_root_folder)
	stamp = datetime.now().strftime("%Y-%m-%d")
	params = {"timezone": args.timezone, "days": args.days}

	trend_dir = outputs_root_folder / "monday_friday_trend" / f"{stamp}_monday_friday_trend"
	within_dir = outputs_root_folder / "within_day_trend" / f"{stamp}_within_day"

	trend = runner.ensure_and_run(
		"weekday_linear_trend",
		params=params,
		output_dir=trend_dir,
		export_pngs=not args.no_pngs,
		export_html=not args.no_html,
		refresh_viz=bool(args.refresh_viz),
		skip_ensure=bool(args.skip_ensure),
		chunk_size=args.chunk_size,
	)
	within = runner.ensure_and_run(
		"within_day_early_late",
		params=params,
		output_dir=within_dir,
		export_pngs=not args.no_pngs,
		export_html=not args.no_html,
		refresh_viz=bool(args.refresh_viz),
		skip_ensure=True,  # within-day uses on-disk NPZs; ensure handled by weekday pass / ODM separately
		chunk_size=args.chunk_size,
	)

	print("\nDONE")
	print(f"Weekday outputs: {trend_dir.as_posix()} (from_cache={trend['from_cache']})")
	print(f"Within-day outputs: {within_dir.as_posix()} (from_cache={within['from_cache']})")
	trends_df = trend["result"].tables.get("trends")
	if trends_df is not None and not trends_df.empty:
		focus = set(params.get("focus_metrics") or [])
		show = trends_df.loc[trends_df["metric"].isin(focus)] if focus else trends_df
		if not show.empty:
			print("\nWeekday linear trends (focus):")
			cols = [c for c in ["metric", "n_days", "slope_per_weekday", "p_value", "fri_minus_mon"] if c in show.columns]
			print(show[cols].to_string(index=False))
	agg = within["result"].tables.get("first_session_early_vs_late_stats")
	if agg is not None and not agg.empty:
		print("\n=== Within-day / first-session early vs late ===")
		print(agg.to_string(index=False))


if __name__ == "__main__":
	main()
