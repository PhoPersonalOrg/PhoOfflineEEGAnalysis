"""Compare EEG session summary metrics between two groups of local dates (e.g. Tue+Thu vs Mon+Wed).

Usage:
    uv run --frozen python run_day_group_comparison.py --group-a 2026-12-08 2026-12-10 --group-b 2026-12-07 2026-12-09
    uv run --frozen python run_day_group_comparison.py --group-a 2026-12-08 2026-12-10 --group-b 2026-12-07 2026-12-09 --label-a "Tue+Thu" --label-b "Mon+Wed" --min-duration-s 120
"""

from __future__ import annotations

import argparse
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from scipy import stats

from main_analyze_run import SpectogramPlottingHelper, outputs_root_folder
from phoofflineeeganalysis.analysis.cross_session import CohortRunner
from phoofflineeeganalysis.analysis.cross_session.metrics import FOCUS_METRICS
from phoofflineeeganalysis.analysis.cross_session.protocol import DEFAULT_TIMEZONE
from phoofflineeeganalysis.analysis.cross_session.selection import sessions_frame_with_local_dates


def main() -> None:
	parser = argparse.ArgumentParser(description="Compare EEG summary metrics between two groups of local dates")
	parser.add_argument("--group-a", nargs="+", required=True, help="Local dates (YYYY-MM-DD) in group A")
	parser.add_argument("--group-b", nargs="+", required=True, help="Local dates (YYYY-MM-DD) in group B")
	parser.add_argument("--label-a", default=None, help="Display label for group A")
	parser.add_argument("--label-b", default=None, help="Display label for group B")
	parser.add_argument("--timezone", default=DEFAULT_TIMEZONE, help="IANA timezone for local-date assignment")
	parser.add_argument("--min-duration-s", type=float, default=60.0, help="Drop sessions shorter than this")
	parser.add_argument("--max-workers", type=int, default=2, help="Parallel XDF processing workers")
	args = parser.parse_args()

	tz = ZoneInfo(args.timezone)
	label_a = args.label_a or "+".join(datetime.strptime(d, "%Y-%m-%d").strftime("%a") for d in args.group_a)
	label_b = args.label_b or "+".join(datetime.strptime(d, "%Y-%m-%d").strftime("%a") for d in args.group_b)
	group_of_date = {**{d: label_a for d in args.group_a}, **{d: label_b for d in args.group_b}}

	runner = CohortRunner(outputs_root=outputs_root_folder)
	sessions = sessions_frame_with_local_dates(runner.catalog, timezone_name=args.timezone)
	sessions = sessions.loc[sessions["local_date"].isin(list(group_of_date.keys()))]
	xdf_paths = [Path(p) for p in sessions["xdf_path"] if Path(p).is_file() and Path(p).stat().st_size > 0]
	print(f"Selected {len(xdf_paths)} non-empty XDF session(s) across {sorted(group_of_date.keys())}")

	rows: List[Dict[str, Any]] = []
	lock = threading.Lock()

	def _sink(idx, eeg_raw, motion_raw, stream_infos, result):
		xdf_filename = None
		if isinstance(stream_infos, pd.DataFrame) and len(stream_infos) > 0 and "xdf_filename" in stream_infos.columns:
			xdf_filename = str(stream_infos["xdf_filename"].iloc[0])
		row = SpectogramPlottingHelper.compute_one_session_summary_row(idx, eeg_raw, result, xdf_filename=xdf_filename, freq_min=1.0, freq_max=40.0)
		if row is not None:
			with lock:
				rows.append(row)

	SpectogramPlottingHelper.process_XDFs_main(included_xdf_paths=xdf_paths, n_most_recent_sessions_to_preprocess=None, should_write_final_merged_eeg_fif=False, absolute_max_workers=args.max_workers, session_catalog=runner.catalog, use_session_catalog=True, retain_in_memory=False, session_sink=_sink, force_computation_goals=["spectogram", "cognitive_spectral"])

	df = pd.DataFrame.from_records(rows)
	if df.empty:
		raise SystemExit("No sessions produced summary metrics")
	meas_utc = pd.to_datetime(df["meas_date"], errors="coerce", utc=True)
	df["local_start"] = meas_utc.dt.tz_convert(tz)
	df["local_date"] = df["local_start"].dt.strftime("%Y-%m-%d")
	df["group"] = df["local_date"].map(group_of_date)
	df = df.loc[df["group"].notna() & (df["duration_s"] >= args.min_duration_s)].drop_duplicates(subset=["meas_date", "duration_s"]).sort_values("duration_s", ascending=False).reset_index(drop=True)
	# Simultaneous recorders (LabRecorder + app) capture the same headset; keep only the longest of overlapping sessions.
	kept_intervals: List[tuple] = []
	keep_mask: List[bool] = []
	for start, dur in zip(df["local_start"], df["duration_s"]):
		end = start + pd.Timedelta(seconds=float(dur))
		overlap_s = sum(max(0.0, (min(end, k_end) - max(start, k_start)).total_seconds()) for k_start, k_end in kept_intervals)
		is_dup = overlap_s > 0.5 * float(dur)
		keep_mask.append(not is_dup)
		if not is_dup:
			kept_intervals.append((start, end))
	## END for start, dur in zip(df["local_start"], df["duration_s"])...

	print(f"Dropped {len(keep_mask) - sum(keep_mask)} session(s) overlapping a longer recording")
	df = df.loc[keep_mask].sort_values("local_start").reset_index(drop=True)

	metrics = [m for m in FOCUS_METRICS if m in df.columns and df[m].notna().any()]
	stat_rows: List[Dict[str, Any]] = []
	for metric in metrics:
		a = df.loc[(df["group"] == label_a) & df[metric].notna()]
		b = df.loc[(df["group"] == label_b) & df[metric].notna()]
		wmean_a = float(np.average(a[metric], weights=a["duration_s"])) if len(a) else float("nan")
		wmean_b = float(np.average(b[metric], weights=b["duration_s"])) if len(b) else float("nan")
		t_p = float(stats.ttest_ind(a[metric], b[metric], equal_var=False).pvalue) if len(a) >= 2 and len(b) >= 2 else float("nan")
		u_p = float(stats.mannwhitneyu(a[metric], b[metric]).pvalue) if len(a) >= 1 and len(b) >= 1 else float("nan")
		pooled_sd = float(np.sqrt((a[metric].var(ddof=1) + b[metric].var(ddof=1)) / 2.0)) if len(a) >= 2 and len(b) >= 2 else float("nan")
		cohens_d = (float(a[metric].mean()) - float(b[metric].mean())) / pooled_sd if pooled_sd and np.isfinite(pooled_sd) else float("nan")
		stat_rows.append({"metric": metric, f"n_{label_a}": len(a), f"n_{label_b}": len(b), f"wmean_{label_a}": wmean_a, f"wmean_{label_b}": wmean_b, f"median_{label_a}": float(a[metric].median()), f"median_{label_b}": float(b[metric].median()), "diff_a_minus_b": wmean_a - wmean_b, "pct_diff": 100.0 * (wmean_a - wmean_b) / abs(wmean_b) if wmean_b else float("nan"), "cohens_d": cohens_d, "welch_p": t_p, "mannwhitney_p": u_p})
	## END for metric in metrics...

	stats_df = pd.DataFrame(stat_rows)
	daily_df = df.groupby(["local_date", "group"]).apply(lambda g: pd.Series({"n_sessions": len(g), "total_min": g["duration_s"].sum() / 60.0, **{m: np.average(g[m].fillna(g[m].mean()), weights=g["duration_s"]) if g[m].notna().any() else np.nan for m in metrics}})).reset_index()

	stamp = datetime.now().strftime("%Y-%m-%d")
	out_dir = outputs_root_folder / "day_group_comparison" / f"{stamp}_{label_a}_vs_{label_b}".replace("+", "")
	out_dir.mkdir(parents=True, exist_ok=True)
	df.to_csv(out_dir / "sessions.csv", index=False)
	daily_df.to_csv(out_dir / "daily.csv", index=False)
	stats_df.to_csv(out_dir / "stats.csv", index=False)

	pd.set_option("display.width", 250)
	pd.set_option("display.max_columns", 40)
	print(f"\n=== Sessions (>= {args.min_duration_s:.0f}s) ===")
	print(df[["local_date", "group", "local_start", "duration_s"] + metrics[:6]].to_string(index=False))
	print("\n=== Daily (duration-weighted) ===")
	print(daily_df.to_string(index=False))
	print(f"\n=== {label_a} vs {label_b} ===")
	print(stats_df.to_string(index=False))
	print(f"\nOutputs: {out_dir.as_posix()}")


if __name__ == "__main__":
	main()
