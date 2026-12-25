"""Compare Monday vs paired next-day Tuesday EEG session summary metrics.

Usage:
    uv run --frozen python run_monday_tuesday_comparison.py
    uv run --frozen python run_monday_tuesday_comparison.py --days 120 --no-pngs
"""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path

from phoofflineeeganalysis.analysis.cross_session import CohortRunner
from phoofflineeeganalysis.analysis.cross_session.protocol import DEFAULT_TIMEZONE

DEFAULT_OUTPUTS_ROOT = Path("C:/AITEMP/PhoOfflineEEGAnalysisOutputs")


def main() -> None:
	parser = argparse.ArgumentParser(description="Paired Monday-vs-Tuesday comparison of EEG session summary metrics")
	parser.add_argument("--outputs-root", type=Path, default=DEFAULT_OUTPUTS_ROOT, help="Root outputs folder")
	parser.add_argument("--timezone", default=DEFAULT_TIMEZONE, help="IANA timezone used for weekday assignment")
	parser.add_argument("--days", type=int, default=120, help="Local-date window length ending today")
	parser.add_argument("--no-pngs", action="store_true", help="Skip Matplotlib PNG exports")
	parser.add_argument("--no-html", action="store_true", help="Skip interactive HTML report export")
	parser.add_argument("--refresh-viz", action="store_true", help="Force re-render of figures/HTML from cached tables")
	parser.add_argument("--skip-ensure", action="store_true", help="Do not compute missing session goals")
	args = parser.parse_args()

	output_dir = Path(args.outputs_root) / "monday_tuesday_comparison" / f"{datetime.now().strftime('%Y-%m-%d')}_monday_tuesday_comparison"
	runner = CohortRunner(outputs_root=args.outputs_root)
	result = runner.ensure_and_run(
		"monday_tuesday_pair",
		params={"timezone": args.timezone, "days": args.days},
		output_dir=output_dir,
		export_pngs=not args.no_pngs,
		export_html=not args.no_html,
		refresh_viz=bool(args.refresh_viz),
		skip_ensure=bool(args.skip_ensure),
	)

	print(f"\n=== Monday vs Tuesday comparison complete ===")
	print(f"from_cache={result['from_cache']} viz_from_cache={result['viz_from_cache']} n_sessions={result['n_sessions']}")
	for label, csv_path in result["csv_paths"].items():
		print(f"{label}: {Path(csv_path).as_posix()}")
	## END for label, csv_path in result["csv_paths"].items()...

	print(f"Paired-line PNGs: {len(result['png_paths'])} file(s) under {(output_dir / 'plots').as_posix()}")
	if result["html_path"] is not None:
		print(f"Interactive HTML report: {Path(result['html_path']).as_posix()}")
	stats_df = result["result"].tables.get("stats")
	if stats_df is not None and not stats_df.empty:
		print("\nPaired statistics (Tuesday − Monday):")
		print(stats_df.to_string(index=False))


if __name__ == "__main__":
	main()
