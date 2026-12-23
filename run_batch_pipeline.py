"""Master batch pipeline: discover/compute EEG sessions, media catalog, transcripts (+ archive DB), behavior/screen video, and cross-session analyses.

Every step is incremental (skips what is already computed) and can run alone or chained via ``all``.

Usage (PowerShell, from the repo root):
    uv run --frozen python run_batch_pipeline.py status --days 120
    uv run --frozen python run_batch_pipeline.py compute --days 120 --limit 20
    uv run --frozen python run_batch_pipeline.py run --days 120 --analysis weekday_linear_trend
    uv run --frozen python run_batch_pipeline.py transcripts-db --transcript-db "$env:OneDrive\\Transcripts\\transcripts.sqlite"
    uv run --frozen python run_batch_pipeline.py all --days 120
    uv run --frozen python run_batch_pipeline.py all --days 120 --also transcribe,transcripts-lsl,behavior,screen --transcribe-format REC_continuous_video_recorder --transcript-recordings-dir "M:\\ScreenRecordings\\EyeTrackerVR_Recordings"

Steps (in ``all`` order): discover, media, transcribe*, transcripts-lsl*, transcripts-db, backfill, compute, binge, behavior*, screen*, interaction*, eye*, run   (* = opt-in via --also)
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import traceback
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence
from zoneinfo import ZoneInfo

import pandas as pd

from phoofflineeeganalysis.analysis.cross_session import CohortRunner
from phoofflineeeganalysis.analysis.cross_session.artifact_accessor import candidate_recording_times_utc
from phoofflineeeganalysis.analysis.cross_session.feature_store import is_filename_key
from phoofflineeeganalysis.analysis.cross_session.protocol import DEFAULT_TIMEZONE
from phoofflineeeganalysis.analysis.cross_session.registry import ensure_default_analyses, get_analysis, registered_analysis_ids
from phoofflineeeganalysis.analysis.cross_session.selection import sessions_frame_with_local_dates
from phoofflineeeganalysis.offline_data_manager.session_catalog import SessionCatalog

REPO_ROOT = Path(__file__).resolve().parent
DEFAULT_WHISPER_REPO = REPO_ROOT.parent / "whisper-timestamped"
ALL_STEPS = ["discover", "media", "transcribe", "transcripts-lsl", "transcripts-db", "backfill", "compute", "binge", "behavior", "screen", "interaction", "eye", "run"]
DEFAULT_ALL_STEPS = ["discover", "media", "transcripts-db", "backfill", "compute", "binge", "run"]
MATCH_TOLERANCE_S = 120.0
# Outputs the summary row + NPZ read. Already-complete sessions skip the graph and yield an empty result, so these are
# forced into the run list (served from the disk node cache when present, so this is cheap).
EXPORT_GOALS = ("spectogram", "eeg_manifold", "cognitive_spectral")


def _progress(message: str, **_kwargs: Any) -> None:
	print(message, flush=True)


def fmt_time_12h(dt: Optional[datetime]) -> str:
	if dt is None:
		return ""
	return f"{dt.hour % 12 or 12}:{dt.minute:02d}{'a' if dt.hour < 12 else 'p'}"


def resolve_window(args: argparse.Namespace) -> tuple:
	tz = ZoneInfo(args.timezone)
	end_local = date.fromisoformat(args.end) if args.end else datetime.now(tz).date()
	start_local = date.fromisoformat(args.start) if args.start else end_local - timedelta(days=int(args.days))
	return start_local, end_local


def window_days(start_local: date, end_local: date) -> List[str]:
	return [(start_local + timedelta(days=i)).isoformat() for i in range((end_local - start_local).days + 1)]


def default_transcript_db() -> Path:
	env = os.environ.get("TRANSCRIPT_ARCHIVE_DB")
	if env:
		return Path(os.path.expandvars(env))
	one_drive = os.environ.get("OneDrive")
	base = Path(one_drive) if one_drive else Path.home()
	return base / "Transcripts" / "transcripts.sqlite"


def whisper_python_cmd(whisper_repo: Path) -> List[str]:
	"""Interpreter for the whisper-timestamped project (its own heavy torch env, never this repo's venv)."""
	venv_py = whisper_repo / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
	if venv_py.is_file():
		return [str(venv_py)]
	return ["uv", "run", "--frozen", "--directory", str(whisper_repo), "python"]


def run_subprocess(cmd: Sequence[str], *, cwd: Path) -> int:
	env = dict(os.environ)
	env.pop("VIRTUAL_ENV", None)
	env.pop("TRANSCRIPT_ARCHIVE_DB", None)  # the pipeline exports the archive once, in transcripts-db
	print(f"$ {' '.join(str(c) for c in cmd)}  (cwd={cwd})", flush=True)
	return subprocess.run([str(c) for c in cmd], cwd=str(cwd), env=env).returncode


def artifact_record(domain: str, analysis_id: str, target_key: str, kind: str, path: Any = None, summary: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
	"""Small catalog row for a step result. Paths and counts only — no parquet, NPZ, or pickle bodies."""
	return {"domain": domain, "analysis_id": analysis_id, "target_key": str(target_key), "kind": kind, "path": "" if path is None else str(path), "summary": dict(summary or {})}


def write_result_json(path: Path, summary: List[Dict[str, Any]]) -> None:
	"""Write the step summary list. Called on success and on failure."""
	dest = Path(path)
	dest.parent.mkdir(parents=True, exist_ok=True)
	dest.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")


def emit_result_json(args: argparse.Namespace, summary: List[Dict[str, Any]]) -> None:
	raw = getattr(args, "result_json", None)
	if raw:
		write_result_json(Path(raw), summary)


def _plain_numbers(value: Any) -> Dict[str, Any]:
	"""Keep int/float/str leaves so a step summary stays JSON-small."""
	if not isinstance(value, dict):
		return {}
	out: Dict[str, Any] = {}
	for key, item in value.items():
		if isinstance(item, (int, float, str, bool)) or item is None:
			out[str(key)] = item
		elif isinstance(item, dict):
			nested = _plain_numbers(item)
			if nested:
				out[str(key)] = nested
	## END for key, item in value.items()...

	return out


def build_status_frame(runner: CohortRunner, *, start_local: date, end_local: date, timezone_name: str, min_size_mb: float, retry_failed: bool) -> pd.DataFrame:
	"""Per catalog session in the local window: has a summary row? has a spectrogram NPZ? needs compute?"""
	sessions = sessions_frame_with_local_dates(runner.catalog, timezone_name=timezone_name)
	if sessions.empty:
		return sessions
	in_window = sessions["local_date"].notna() & (sessions["local_date"] >= start_local.isoformat()) & (sessions["local_date"] <= end_local.isoformat())
	df = sessions.loc[in_window].copy()
	runner.backfill_summaries()
	feats = runner.feature_store.load_frame()
	path_keyed: set = set()
	filename_meas: Dict[str, List[datetime]] = {}
	if not feats.empty:
		for store_path, name, meas in zip(feats["_xdf_path"], feats.get("xdf_filename", feats["_xdf_path"]), feats.get("meas_date", pd.Series([None] * len(feats)))):
			if not is_filename_key(store_path):
				path_keyed.add(str(store_path))
				continue
			ts = pd.to_datetime(meas, utc=True, errors="coerce")
			filename_meas.setdefault(str(name), []).append(ts.to_pydatetime() if not pd.isna(ts) else None)
		## END for store_path, name, meas in zip(...)...

	name_counts = sessions["xdf_filename"].value_counts().to_dict()
	runner.artifacts.index_spectrograms(force=True)
	tz = ZoneInfo(timezone_name)
	rows: List[Dict[str, Any]] = []
	for _, row in df.iterrows():
		p = Path(str(row["xdf_path"]))
		name = str(row.get("xdf_filename") or p.name)
		exists = p.is_file()
		size_mb = (p.stat().st_size / 1e6) if exists else 0.0
		rec = row.get("recording_datetime")
		has_summary = str(p.resolve()) in path_keyed
		if not has_summary and name in filename_meas:
			if int(name_counts.get(name, 0)) <= 1:
				has_summary = True
			else:
				cands = candidate_recording_times_utc(name, rec, timezone_name=timezone_name)
				has_summary = any(m is not None and abs((m - c).total_seconds()) <= MATCH_TOLERANCE_S for m in filename_meas[name] for c in cands)
		npz = runner.artifacts.resolve_spectrogram_npz({"xdf_filename": name, "recording_datetime": rec}, tolerance_s=MATCH_TOLERANCE_S)
		catalog_status = str(row.get("status") or "")
		rec_local = None
		if isinstance(rec, datetime):
			rec_local = (rec if rec.tzinfo is not None else rec.replace(tzinfo=timezone.utc)).astimezone(tz)
		eligible = exists and size_mb >= float(min_size_mb) and (retry_failed or catalog_status.lower() != "failed")
		rows.append({
			"local_date": row["local_date"],
			"weekday_name": row.get("weekday_name"),
			"time_local": fmt_time_12h(rec_local),
			"session": SessionCatalog.display_filename_for_xdf_path(p, name),
			"size_mb": round(size_mb, 2),
			"catalog_status": catalog_status,
			"has_summary": bool(has_summary),
			"has_npz": npz is not None,
			"needs_compute": bool(eligible and (not has_summary or npz is None)),
			"npz_path": str(npz) if npz is not None else "",
			"xdf_path": str(p),
			"_sort_dt": rec_local.isoformat() if rec_local is not None else "",
		})
	## END for _, row in df.iterrows()...

	out = pd.DataFrame.from_records(rows)
	if out.empty:
		return out
	return out.sort_values(["local_date", "_sort_dt"], ascending=False, kind="stable").drop(columns=["_sort_dt"]).reset_index(drop=True)


def print_status(status: pd.DataFrame, *, verbose: bool) -> None:
	if status.empty:
		print("No catalog sessions in window.")
		return
	per_day = status.groupby(["local_date", "weekday_name"], sort=False).agg(n_sessions=("xdf_path", "size"), n_summary=("has_summary", "sum"), n_npz=("has_npz", "sum"), n_need=("needs_compute", "sum")).reset_index()
	print(per_day.to_string(index=False))
	print(f"\nTOTAL: {len(status)} sessions, {int(status['has_summary'].sum())} with summary, {int(status['has_npz'].sum())} with NPZ, {int(status['needs_compute'].sum())} need compute")
	if verbose:
		need = status.loc[status["needs_compute"]]
		if not need.empty:
			print("\nNeed compute:")
			print(need[["local_date", "time_local", "session", "size_mb", "has_summary", "has_npz"]].to_string(index=False))


# ==================================================================================================================== #
# Steps                                                                                                                #
# ==================================================================================================================== #

def step_discover(runner: CohortRunner, args: argparse.Namespace) -> Dict[str, Any]:
	n = runner.service.discover_sessions(enrich_streams=bool(args.enrich_streams), progress=_progress)
	return {"upserted": n, "artifacts": [artifact_record("eeg", "discover", "", "db", runner.catalog.db_path, {"upserted": int(n)})]}


def step_media(runner: CohortRunner, args: argparse.Namespace) -> Dict[str, Any]:
	res = runner.service.ingest_media(force_rebuild=bool(args.force), progress=_progress)
	info = {k: v for k, v in dict(res).items() if isinstance(v, (int, float, str))}
	info["artifacts"] = [artifact_record("media", "media", "", "db", runner.service.media_catalog.db_path, _plain_numbers(res if isinstance(res, dict) else {}))]
	return info


def step_transcribe(runner: CohortRunner, args: argparse.Namespace) -> Dict[str, Any]:
	if not args.transcribe_format:
		raise ValueError("transcribe needs at least one --transcribe-format (e.g. REC_continuous_video_recorder)")
	whisper_repo = Path(args.whisper_repo)
	codes: Dict[str, int] = {}
	for fmt_id in args.transcribe_format:
		cmd = whisper_python_cmd(whisper_repo) + ["-m", "scripts.process_recordings", "--format", fmt_id]
		codes[fmt_id] = run_subprocess(cmd, cwd=whisper_repo)
	## END for fmt_id in args.transcribe_format...

	failed = [k for k, v in codes.items() if v != 0]
	if failed:
		raise RuntimeError(f"transcription failed for formats {failed} (exit codes {codes})")
	return {"formats": list(codes), "artifacts": [artifact_record("transcripts", "transcribe", fmt_id, "log", "", {"exit_code": int(code)}) for fmt_id, code in codes.items()]}


def step_transcripts_lsl(runner: CohortRunner, args: argparse.Namespace) -> Dict[str, Any]:
	"""Convert transcript JSONs to LSL .fif streams, then sync them into the folder main_analyze_run merges into sessions."""
	if not args.transcript_recordings_dir:
		raise ValueError("transcripts-lsl needs at least one --transcript-recordings-dir")
	from main_analyze_run import WhisperVideoTranscripts_LSL_Converted as lsl_dest

	whisper_repo = Path(args.whisper_repo)
	lsl_dest = Path(lsl_dest)
	lsl_dest.mkdir(parents=True, exist_ok=True)
	n_copied = 0
	for rec_dir in args.transcript_recordings_dir:
		code = run_subprocess(whisper_python_cmd(whisper_repo) + ["-m", "scripts.transcript_to_lsl", str(rec_dir)], cwd=whisper_repo)
		if code != 0:
			raise RuntimeError(f"transcript_to_lsl failed for {rec_dir} (exit {code})")
		src_dir = Path(rec_dir) / "transcriptions" / "LSL_Converted"
		for src in src_dir.glob("*.lsl.fif"):
			dest = lsl_dest / src.name
			if not dest.exists() or dest.stat().st_mtime < src.stat().st_mtime:
				shutil.copy2(src, dest)
				n_copied += 1
		## END for src in src_dir.glob("*.lsl.fif")...

	## END for rec_dir in args.transcript_recordings_dir...

	print(f"Synced {n_copied} LSL transcript stream(s) into {lsl_dest.as_posix()}")
	return {"copied": n_copied, "dest": lsl_dest.as_posix(), "artifacts": [artifact_record("transcripts", "transcripts-lsl", "", "dir", lsl_dest, {"copied": int(n_copied)})]}


def step_transcripts_db(runner: CohortRunner, args: argparse.Namespace) -> Dict[str, Any]:
	"""Refresh *.arm.config filelists (optional) and export the portable transcript archive (SQLite + FTS5)."""
	whisper_repo = Path(args.whisper_repo)
	for cfg in args.arm_config or []:
		code = run_subprocess(whisper_python_cmd(whisper_repo) + ["-m", "scripts.scan_from_config", str(cfg), "--write-back"], cwd=whisper_repo)
		if code != 0:
			print(f"  WARN: scan_from_config exited {code} for {cfg}")
	## END for cfg in args.arm_config or []...

	exe_name = "transcript_browser.exe" if os.name == "nt" else "transcript_browser"
	rs_dir = whisper_repo / "transcript_browser_rs"
	exe = rs_dir / "target" / "release" / exe_name
	if not exe.is_file():
		print("Building transcript_browser (release)...")
		if run_subprocess(["cargo", "build", "--release"], cwd=rs_dir) != 0 or not exe.is_file():
			raise RuntimeError("cargo build of transcript_browser_rs failed (install Rust from https://rustup.rs)")
	db = Path(args.transcript_db) if args.transcript_db else default_transcript_db()
	db.parent.mkdir(parents=True, exist_ok=True)
	cmd: List[str] = [str(exe), "export", "--db", str(db)]
	for cfg in args.arm_config or []:
		cmd += ["--config", str(cfg)]
	for d in args.transcript_dir or []:
		cmd += ["--dir", str(d)]
	if args.arm_config or args.transcript_dir:
		cmd.append("--known-defaults")
	if args.transcripts_prune:
		cmd.append("--prune")
	if args.force:
		cmd.append("--force")
	code = run_subprocess(cmd, cwd=whisper_repo)
	if code != 0:
		raise RuntimeError(f"transcript_browser export exited {code}")
	# Release builds use the Windows GUI subsystem (no stdout), so report from the archive itself.
	with sqlite3.connect(str(db)) as conn:
		counts = {t: int(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]) for t in ("recordings", "segments", "words")}
	print(f"Transcript archive {db.as_posix()}: {counts['recordings']} recordings, {counts['segments']} segments, {counts['words']} words ({db.stat().st_size / 1e6:.0f} MB)")
	info = {"db": db.as_posix(), **counts}
	info["artifacts"] = [artifact_record("transcripts", "transcripts-db", "", "db", db, dict(counts))]
	return info


def step_backfill(runner: CohortRunner, args: argparse.Namespace) -> Dict[str, Any]:
	n = runner.backfill_summaries(only_changed=not bool(args.force))
	print(f"Backfilled {n} summary row(s) from {len(runner.summary_csvs())} CSV(s) into {runner.feature_store.db_path.as_posix()}")
	return {"rows": n, "artifacts": [artifact_record("eeg", "session_summary_v1", "", "db", runner.feature_store.db_path, {"rows": int(n)})]}


def _eligible_paths_missing_recipe_goals(runner: CohortRunner, status: pd.DataFrame, args: argparse.Namespace) -> List[Path]:
	"""Eligible window sessions whose catalog provenance is missing any current recipe goal (including optional extras)."""
	from phoofflineeeganalysis.offline_data_manager.computation_recipe import effective_goals, recipe_from_process_defaults

	if status.empty:
		return []
	goals = list(effective_goals(recipe_from_process_defaults(runner.service.paths.process_defaults)))
	if not goals:
		return []
	prov = runner.catalog.list_computations()
	have: Dict[str, set] = {}
	if not prov.empty and "xdf_path" in prov.columns and "node_id" in prov.columns:
		for stored_path, node_id in zip(prov["xdf_path"], prov["node_id"]):
			have.setdefault(str(stored_path), set()).add(str(node_id))
		## END for stored_path, node_id in zip(prov["xdf_path"], prov["node_id"])...

	min_size = float(args.min_size_mb)
	retry_failed = bool(args.retry_failed)
	out: List[Path] = []
	for _, row in status.iterrows():
		size_mb = float(row["size_mb"])
		catalog_status = str(row.get("catalog_status") or "")
		eligible = size_mb >= min_size and (retry_failed or catalog_status.lower() != "failed")
		if not eligible:
			continue
		p = Path(str(row["xdf_path"]))
		present = have.get(str(p), set())
		if not present:
			try:
				present = have.get(str(p.resolve()), set())
			except OSError:
				present = set()
		if any(goal not in present for goal in goals):
			out.append(p)
	## END for _, row in status.iterrows()...

	return out


def step_compute(runner: CohortRunner, args: argparse.Namespace) -> Dict[str, Any]:
	"""Compute sessions lacking a summary row, spectrogram NPZ, or any current recipe goal; exports summary + NPZ per session (path-keyed, so recording.xdf never collides)."""
	from main_analyze_run import SpectogramPlottingHelper

	start_local, end_local = resolve_window(args)
	status = build_status_frame(runner, start_local=start_local, end_local=end_local, timezone_name=args.timezone, min_size_mb=args.min_size_mb, retry_failed=bool(args.retry_failed))
	recipe_gap = _eligible_paths_missing_recipe_goals(runner, status, args)
	recipe_gap_keys = {str(p) for p in recipe_gap}
	need: List[Path] = []
	n_recipe_only = 0
	if not status.empty:
		for raw_path, needs_summary in zip(status["xdf_path"], status["needs_compute"]):
			p = Path(str(raw_path))
			missing_goals = str(p) in recipe_gap_keys
			if bool(needs_summary) or missing_goals:
				if missing_goals and not bool(needs_summary):
					n_recipe_only += 1
				need.append(p)
		## END for raw_path, needs_summary in zip(status["xdf_path"], status["needs_compute"])...

	if args.limit is not None:
		need = need[:int(args.limit)]
	print(f"{len(need)} session(s) to compute in {start_local}..{end_local} (newest first; {n_recipe_only} already had summary/NPZ but are missing recipe goals)")
	if args.dry_run or not need:
		for p in need:
			print(f"  {SessionCatalog.display_filename_for_xdf_path(p)}  {p}")
		## END for p in need...

		return {"n_need": len(need), "dry_run": bool(args.dry_run), "artifacts": [artifact_record("eeg", "compute", f"{start_local}..{end_local}", "status", "", {"n_need": len(need), "dry_run": bool(args.dry_run)})]}

	stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
	summary_dir = runner.outputs_root / "session_summaries"
	summary_dir.mkdir(parents=True, exist_ok=True)
	summary_csv = summary_dir / f"{stamp}_batch_session_summaries.csv"
	npz_prefix = datetime.now().strftime("%Y-%m-%d_")
	used_ids: set = set()
	summary_rows: List[Dict[str, Any]] = []
	n_npz = 0
	current_chunk: List[Path] = []

	def _sink(idx, eeg_raw, motion_raw, stream_infos, result):
		nonlocal n_npz
		xdf_path = current_chunk[idx]
		row = SpectogramPlottingHelper.compute_one_session_summary_row(idx, eeg_raw, result, xdf_filename=xdf_path.name, freq_min=1.0, freq_max=40.0)
		if row is not None:
			row["xdf_path"] = str(xdf_path.resolve())
			runner.feature_store.upsert_summary_row(row, xdf_path=xdf_path)
			summary_rows.append(row)
		npz_path = SpectogramPlottingHelper.export_one_session_spectrogram_npz(idx, eeg_raw, result, runner.outputs_root, freq_min=1.0, freq_max=40.0, filename_prefix=npz_prefix, motion_raw=motion_raw, used_session_ids=used_ids)
		if npz_path is not None:
			n_npz += 1
		print(f"  exported {SessionCatalog.display_filename_for_xdf_path(xdf_path)}: summary={'yes' if row is not None else 'no'} npz={Path(npz_path).name if npz_path else 'none'}", flush=True)

	chunk_size = max(1, int(args.chunk_size))
	t0 = time.time()
	for start in range(0, len(need), chunk_size):
		current_chunk[:] = [p for p in need[start:start + chunk_size] if p.is_file()]
		if not current_chunk:
			continue
		print(f"\n[chunk {start // chunk_size + 1}/{(len(need) + chunk_size - 1) // chunk_size}] {[SessionCatalog.display_filename_for_xdf_path(p) for p in current_chunk]}", flush=True)
		runner.service.compute_sessions(current_chunk, progress=_progress, session_sink=_sink, force_computation_goals=list(EXPORT_GOALS), should_write_final_merged_eeg_fif=bool(args.write_fif), warm_timeline_bundles=bool(args.warm_timeline), absolute_max_workers=int(args.workers))
		if summary_rows:
			pd.DataFrame.from_records(summary_rows).to_csv(summary_csv, index=False)
		gc.collect()
	## END for start in range(0, len(need), chunk_size)...

	print(f"\nComputed {len(need)} session(s) in {time.time() - t0:.0f}s: {len(summary_rows)} summary row(s), {n_npz} NPZ(s)" + (f"; summaries CSV: {summary_csv.as_posix()}" if summary_rows else ""))
	artifacts = [artifact_record("eeg", "session_summary_v1", "", "db", runner.feature_store.db_path, {"n_summary": len(summary_rows), "n_computed": len(need), "n_npz": n_npz})]
	if summary_rows:
		artifacts.append(artifact_record("eeg", "session_summary_v1", "", "csv", summary_csv, {"n_summary": len(summary_rows)}))
	artifacts.append(artifact_record("eeg", "spectrogram", "", "dir", runner.outputs_root, {"n_npz": n_npz}))
	return {"n_computed": len(need), "n_summary": len(summary_rows), "n_npz": n_npz, "artifacts": artifacts}


def step_binge(runner: CohortRunner, args: argparse.Namespace) -> Dict[str, Any]:
	"""Classify sleep-window binge epochs from IOGraph and interaction focus."""
	from phopybehavioralhelper.bootstrap import ensure_loaded

	ensure_loaded()
	start_local, end_local = resolve_window(args)
	results = runner.service.compute_binge_days(window_days(start_local, end_local), progress=_progress, force=bool(args.force))
	artifacts: List[Dict[str, Any]] = []
	for day, result in results.items():
		print(f"  {day}: status={result.status} intervals={result.n_intervals} minutes={result.n_minutes:.0f} skipped={result.skipped}")
		manifest = Path(result.day_dir).joinpath("manifest.json") if result.day_dir else ""
		artifacts.append(artifact_record("binge", "binge", str(day), "manifest", manifest, {"status": result.status, "n_intervals": int(result.n_intervals), "n_minutes": float(result.n_minutes), "skipped": bool(result.skipped)}))
	## END for day, result in results.items()...
	return {"n_days": len(results), "artifacts": artifacts}


def step_behavior(runner: CohortRunner, args: argparse.Namespace) -> Dict[str, Any]:
	start_local, end_local = resolve_window(args)
	res = runner.service.compute_behavior_days(window_days(start_local, end_local), progress=_progress, force=bool(args.force))
	days = res.get("days", {}) if isinstance(res, dict) else {}
	artifacts: List[Dict[str, Any]] = []
	for day, r in days.items():
		print(f"  {day}: status={r.status} videos={r.n_videos} intervals={len(r.intervals)}")
		manifest = Path(r.day_dir).joinpath("manifest.json") if getattr(r, "day_dir", None) else ""
		artifacts.append(artifact_record("behavior", "behavior_video", str(day), "manifest", manifest, {"status": r.status, "n_videos": int(r.n_videos), "n_intervals": int(len(r.intervals))}))
	## END for day, r in days.items()...

	return {"n_days": len(days), "artifacts": artifacts}


def step_interaction(runner: CohortRunner, args: argparse.Namespace) -> Dict[str, Any]:
	start_local, end_local = resolve_window(args)
	res = runner.service.compute_interaction_days(window_days(start_local, end_local), progress=_progress, force=bool(args.force))
	artifacts: List[Dict[str, Any]] = []
	for day, r in (res or {}).items():
		print(f"  {day}: status={r.status} logs={r.n_logs} intervals={len(r.intervals)}")
		manifest = Path(r.day_dir).joinpath("manifest.json") if getattr(r, "day_dir", None) else ""
		artifacts.append(artifact_record("interaction", "interaction", str(day), "manifest", manifest, {"status": r.status, "n_logs": int(r.n_logs), "n_events": int(r.n_events), "n_intervals": int(len(r.intervals))}))
	## END for day, r in (res or {}).items()...

	return {"n_days": len(res or {}), "artifacts": artifacts}


def step_eye(runner: CohortRunner, args: argparse.Namespace) -> Dict[str, Any]:
	start_local, end_local = resolve_window(args)
	res = runner.service.compute_eye_days(window_days(start_local, end_local), progress=_progress, force=bool(args.force))
	days = res.get("days", {}) if isinstance(res, dict) else {}
	artifacts: List[Dict[str, Any]] = []
	for day, r in days.items():
		print(f"  {day}: status={r.status} videos={r.n_videos} intervals={len(r.intervals)}")
		manifest = Path(r.day_dir).joinpath("manifest.json") if getattr(r, "day_dir", None) else ""
		artifacts.append(artifact_record("eye", "eye_video", str(day), "manifest", manifest, {"status": r.status, "n_videos": int(r.n_videos), "n_intervals": int(len(r.intervals))}))
	## END for day, r in days.items()...

	return {"n_days": len(days), "artifacts": artifacts}


def step_screen(runner: CohortRunner, args: argparse.Namespace) -> Dict[str, Any]:
	start_local, end_local = resolve_window(args)
	res = runner.service.compute_screen_days(window_days(start_local, end_local), progress=_progress, force=bool(args.force))
	artifacts: List[Dict[str, Any]] = []
	for day, r in (res or {}).items():
		print(f"  {day}: status={r.status} videos={r.n_videos} intervals={len(r.intervals)}")
		manifest = Path(r.day_dir).joinpath("manifest.json") if getattr(r, "day_dir", None) else ""
		artifacts.append(artifact_record("screen", "screen_recording", str(day), "manifest", manifest, {"status": r.status, "n_videos": int(r.n_videos), "n_events": int(r.n_events), "n_intervals": int(len(r.intervals))}))
	## END for day, r in (res or {}).items()...

	return {"n_days": len(res or {}), "artifacts": artifacts}


def step_run(runner: CohortRunner, args: argparse.Namespace) -> Dict[str, Any]:
	ensure_default_analyses()
	start_local, end_local = resolve_window(args)
	analysis_ids = list(args.analysis) if args.analysis else registered_analysis_ids()
	results: Dict[str, Any] = {}
	artifacts: List[Dict[str, Any]] = []
	window_key = f"{start_local}..{end_local}"
	for analysis_id in analysis_ids:
		print(f"\n=== {analysis_id} ({start_local}..{end_local}) ===", flush=True)
		out = runner.ensure_and_run(analysis_id, params={"timezone": args.timezone, "start_local": start_local, "end_local": end_local}, export_pngs=not args.no_pngs, export_html=not args.no_html, refresh_viz=bool(args.refresh_viz), chunk_size=int(args.chunk_size), progress=_progress)
		print(f"  sessions={out['n_sessions']} from_cache={out['from_cache']} viz_from_cache={out['viz_from_cache']}")
		print(f"  output: {Path(out['output_dir']).as_posix()}")
		if out.get("html_path"):
			print(f"  report: {Path(out['html_path']).as_posix()}")
		table_counts: Dict[str, int] = {}
		for name, df in (out["result"].tables or {}).items():
			print(f"  table {name}: {len(df)} row(s)")
			table_counts[str(name)] = int(len(df))
		## END for name, df in (out["result"].tables or {}).items()...

		results[analysis_id] = {"n_sessions": out["n_sessions"], "from_cache": out["from_cache"], "output_dir": str(out["output_dir"])}
		artifacts.append(artifact_record("cross_session", analysis_id, window_key, "dir", out["output_dir"], {"n_sessions": out["n_sessions"], "from_cache": out["from_cache"], "tables": table_counts}))
	## END for analysis_id in analysis_ids...

	return {"analyses": results, "artifacts": artifacts}


STEP_FUNCS: Dict[str, Callable[[CohortRunner, argparse.Namespace], Dict[str, Any]]] = {
	"discover": step_discover,
	"media": step_media,
	"transcribe": step_transcribe,
	"transcripts-lsl": step_transcripts_lsl,
	"transcripts-db": step_transcripts_db,
	"backfill": step_backfill,
	"compute": step_compute,
	"binge": step_binge,
	"behavior": step_behavior,
	"screen": step_screen,
	"interaction": step_interaction,
	"eye": step_eye,
	"run": step_run,
}


# ==================================================================================================================== #
# CLI                                                                                                                  #
# ==================================================================================================================== #

def build_parser() -> argparse.ArgumentParser:
	common = argparse.ArgumentParser(add_help=False)
	win = common.add_argument_group("window")
	win.add_argument("--days", type=int, default=92, help="Window length in local days ending today/--end (default 92)")
	win.add_argument("--start", default=None, help="First local day YYYY-MM-DD (overrides --days)")
	win.add_argument("--end", default=None, help="Last local day YYYY-MM-DD (default today)")
	win.add_argument("--timezone", default=DEFAULT_TIMEZONE, help="IANA timezone for local dates")
	win.add_argument("--outputs-root", default=None, help="Analysis outputs root (default: main_analyze_run.outputs_root_folder)")
	win.add_argument("--force", action="store_true", help="Recompute/re-ingest even when cached (backfill, media, behavior, screen, interaction, eye, transcripts export)")
	comp = common.add_argument_group("eeg compute")
	comp.add_argument("--min-size-mb", type=float, default=2.0, help="Skip XDFs smaller than this (default 2 MB)")
	comp.add_argument("--limit", type=int, default=None, help="Compute at most N sessions (newest first)")
	comp.add_argument("--chunk-size", type=int, default=3, help="Sessions per compute chunk (memory is released between chunks)")
	comp.add_argument("--workers", type=int, default=2, help="Parallel XDF workers per chunk")
	comp.add_argument("--retry-failed", action="store_true", help="Also retry sessions the catalog marks failed")
	comp.add_argument("--write-fif", action="store_true", help="Also write merged EEG .fif per session (slow)")
	comp.add_argument("--warm-timeline", action="store_true", help="Warm pyPhoTimeline bundles after each chunk")
	comp.add_argument("--enrich-streams", action="store_true", help="discover: also read XDF stream headers")
	comp.add_argument("--dry-run", action="store_true", help="compute: list what would be computed")
	an = common.add_argument_group("cross-session analyses")
	an.add_argument("--analysis", action="append", default=[], help="Analysis id to run (repeatable; default all registered)")
	an.add_argument("--no-pngs", action="store_true", help="Skip PNG figure export")
	an.add_argument("--no-html", action="store_true", help="Skip interactive HTML report export")
	an.add_argument("--refresh-viz", action="store_true", help="Re-render figures from cached tables")
	tr = common.add_argument_group("transcripts")
	tr.add_argument("--whisper-repo", default=str(DEFAULT_WHISPER_REPO), help="whisper-timestamped checkout")
	tr.add_argument("--transcript-db", default=None, help="Transcript archive path (default $TRANSCRIPT_ARCHIVE_DB, else %%OneDrive%%/Transcripts/transcripts.sqlite)")
	tr.add_argument("--arm-config", action="append", default=[], help="*.arm.config to rescan + export (repeatable)")
	tr.add_argument("--transcript-dir", action="append", default=[], help="Extra transcript folder to export (repeatable)")
	tr.add_argument("--transcripts-prune", action="store_true", help="Drop archive rows whose transcript files disappeared")
	tr.add_argument("--transcribe-format", action="append", default=[], help="Recording format id to batch-transcribe (repeatable)")
	tr.add_argument("--transcript-recordings-dir", action="append", default=[], help="Recordings dir whose transcriptions/ go to LSL (repeatable)")
	common.add_argument("--verbose", "-v", action="store_true", help="More detail (status: list sessions needing compute)")
	common.add_argument("--result-json", default=None, help="Write the step summary list as JSON to this path (also on failure)")

	parser = argparse.ArgumentParser(description="Master batch pipeline for EEG sessions, media, transcripts and cross-session analyses", formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
	sub = parser.add_subparsers(dest="cmd", required=True)
	sub.add_parser("list", parents=[common], help="List steps and registered cross-session analyses")
	sub.add_parser("status", parents=[common], help="Per-day coverage (summary rows / NPZs / needs compute); writes _batch_status.csv")
	for step in ALL_STEPS:
		sub.add_parser(step, parents=[common], help=(STEP_FUNCS[step].__doc__ or step).strip().splitlines()[0])
	## END for step in ALL_STEPS...

	p_all = sub.add_parser("all", parents=[common], help=f"Run steps in order (default: {','.join(DEFAULT_ALL_STEPS)})")
	p_all.add_argument("--steps", default=",".join(DEFAULT_ALL_STEPS), help="Comma-separated steps to run")
	p_all.add_argument("--also", default="", help=f"Extra steps to add (e.g. transcribe,transcripts-lsl,behavior,screen,interaction,eye)")
	p_all.add_argument("--skip", default="", help="Steps to remove")
	p_all.add_argument("--stop-on-error", action="store_true", help="Abort the chain at the first failing step")
	p_cc = sub.add_parser("clear-cache", parents=[common], help="Delete cached cohort results (forces recompute of analyses)")
	p_cc.add_argument("--yes", action="store_true", help="Actually delete")
	return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
	from phopybehavioralhelper.bootstrap import ensure_loaded

	ensure_loaded()
	args = build_parser().parse_args(argv)
	if args.outputs_root:
		outputs_root = Path(args.outputs_root)
	else:
		from main_analyze_run import outputs_root_folder
		outputs_root = Path(outputs_root_folder)
	runner = CohortRunner(outputs_root=outputs_root)

	if args.cmd == "list":
		ensure_default_analyses()
		print("Steps: " + ", ".join(ALL_STEPS) + f"\n  all default: {','.join(DEFAULT_ALL_STEPS)}")
		print("\nCross-session analyses:")
		listed: List[str] = []
		for aid in registered_analysis_ids():
			a = get_analysis(aid)
			print(f"  {aid:<26} v{a.version} viz{a.viz_version}  feature_sets={list(a.requires_feature_sets)} artifacts={list(a.requires_artifacts)} goals={list(a.requires_session_goals)}")
			listed.append(aid)
		## END for aid in registered_analysis_ids()...

		emit_result_json(args, [{"step": "list", "ok": True, "seconds": 0.0, "info": {"steps": list(ALL_STEPS), "default_all": list(DEFAULT_ALL_STEPS), "analyses": listed}}])
		return 0

	if args.cmd == "status":
		t0 = time.time()
		start_local, end_local = resolve_window(args)
		status = build_status_frame(runner, start_local=start_local, end_local=end_local, timezone_name=args.timezone, min_size_mb=args.min_size_mb, retry_failed=bool(args.retry_failed))
		print(f"Window {start_local}..{end_local} ({args.timezone}); feature store: {runner.feature_store.db_path.as_posix()}\n")
		print_status(status, verbose=bool(args.verbose))
		csv_path = outputs_root / "session_summaries" / "_batch_status.csv"
		if not status.empty:
			csv_path.parent.mkdir(parents=True, exist_ok=True)
			status.to_csv(csv_path, index=False)
			print(f"\nWrote {csv_path.as_posix()}")
		n_need = int(status["needs_compute"].sum()) if not status.empty and "needs_compute" in status.columns else 0
		emit_result_json(args, [{"step": "status", "ok": True, "seconds": round(time.time() - t0, 1), "info": {"n_sessions": int(len(status)), "n_need": n_need, "artifacts": [artifact_record("eeg", "status", f"{start_local}..{end_local}", "csv", csv_path if not status.empty else "", {"n_sessions": int(len(status)), "n_need": n_need})]}}])
		return 0

	if args.cmd == "clear-cache":
		root = runner.result_cache.root
		targets = [root / a for a in args.analysis] if args.analysis else [root]
		for t in targets:
			print(f"{'Deleting' if args.yes else 'Would delete'} {t.as_posix()}")
			if args.yes and t.exists():
				shutil.rmtree(t)
		## END for t in targets...

		emit_result_json(args, [{"step": "clear-cache", "ok": True, "seconds": 0.0, "info": {"deleted": bool(args.yes), "targets": [t.as_posix() for t in targets]}}])
		return 0

	if args.cmd == "all":
		wanted = [s.strip() for s in args.steps.split(",") if s.strip()] + [s.strip() for s in args.also.split(",") if s.strip()]
		skip = {s.strip() for s in args.skip.split(",") if s.strip()}
		unknown = [s for s in list(wanted) + list(skip) if s not in STEP_FUNCS]
		if unknown:
			print(f"Unknown step(s): {unknown}; valid: {ALL_STEPS}", file=sys.stderr)
			emit_result_json(args, [{"step": "all", "ok": False, "seconds": 0.0, "info": f"Unknown step(s): {unknown}"}])
			return 2
		steps = [s for s in ALL_STEPS if s in wanted and s not in skip]
	else:
		steps = [args.cmd]

	summary: List[Dict[str, Any]] = []
	for step in steps:
		print(f"\n{'=' * 30} [{step}] {'=' * 30}", flush=True)
		t0 = time.time()
		try:
			info = STEP_FUNCS[step](runner, args)
			summary.append({"step": step, "ok": True, "seconds": round(time.time() - t0, 1), "info": info})
		except KeyboardInterrupt:
			summary.append({"step": step, "ok": False, "seconds": round(time.time() - t0, 1), "info": "interrupted"})
			print("\nInterrupted.", file=sys.stderr)
			break
		except Exception as e:
			summary.append({"step": step, "ok": False, "seconds": round(time.time() - t0, 1), "info": f"{type(e).__name__}: {e}"})
			traceback.print_exc()
			print(f"\n[{step}] FAILED: {type(e).__name__}: {e}", file=sys.stderr)
			if len(steps) == 1 or getattr(args, "stop_on_error", False):
				break
	## END for step in steps...

	if len(steps) > 1:
		print(f"\n{'=' * 30} pipeline summary {'=' * 30}")
		for s in summary:
			print(f"  {'OK  ' if s['ok'] else 'FAIL'} {s['step']:<16} {s['seconds']:>8.1f}s  {s['info']}")
		## END for s in summary...

	emit_result_json(args, summary)
	return 0 if all(s["ok"] for s in summary) and len(summary) == len(steps) else 1


if __name__ == "__main__":
	sys.exit(main())
