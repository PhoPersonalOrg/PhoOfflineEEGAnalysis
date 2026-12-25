"""Day pipeline: IOGraph mouse and/or interaction app_focus inside sleep → binge epochs."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Optional, Sequence, Union

import pandas as pd

from phoofflineeeganalysis.behavior_video.timeutils import parse_day
from phoofflineeeganalysis.binge_epochs.interaction_load import load_interaction_intervals
from phoofflineeeganalysis.binge_epochs.iograph_load import iograph_csv_source_stamp, load_iograph_detail_for_day, resolve_iograph_csv_dirs, resolve_iograph_sqlite_path
from phoofflineeeganalysis.binge_epochs.store import BingeDayIndex, BingeEpochStore, default_binge_output_root


@dataclass
class BingeDayResult:
    day: str
    status: str
    n_intervals: int
    n_minutes: float
    day_dir: Optional[Path]
    skipped: bool = False


def _source_stamp(xdf_paths: Sequence[Union[str, Path]], interaction_path: Optional[Path], sqlite_path: Optional[Path] = None, csv_stamp: str = "") -> str:
    parts = []
    for raw in xdf_paths:
        path = Path(raw)
        try:
            stat = path.stat()
            parts.append(f"{path.resolve()}|{stat.st_mtime_ns}|{stat.st_size}")
        except OSError:
            parts.append(str(path))
    ## END for raw in xdf_paths...

    if sqlite_path is not None and sqlite_path.is_file():
        stat = sqlite_path.stat()
        parts.append(f"sqlite|{sqlite_path.resolve()}|{stat.st_mtime_ns}|{stat.st_size}")
    if csv_stamp:
        parts.append(f"csv|{csv_stamp}")
    if interaction_path is not None and interaction_path.is_file():
        stat = interaction_path.stat()
        parts.append(f"interaction|{stat.st_mtime_ns}|{stat.st_size}")
    digest = hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()
    return digest


def compute_binge_day(day: Any, xdf_paths: Sequence[Union[str, Path]], *,
                      force: bool = False, output_root: Optional[Union[str, Path]] = None, interaction_root: Optional[Union[str, Path]] = None,
                      detail_df: Optional[pd.DataFrame] = None, interaction_intervals_df: Optional[pd.DataFrame] = None,
                      sqlite_path: Optional[Union[str, Path]] = None, csv_dir: Optional[Union[str, Path]] = None) -> BingeDayResult:
    """Classify one calendar day and persist epochs. Either signal source may be absent."""
    from phopybehavioralhelper.bootstrap import classify_binge_epochs, ensure_loaded

    ensure_loaded()
    day_date: date = parse_day(day)
    day_key = day_date.isoformat()
    store = BingeEpochStore(output_root or default_binge_output_root())
    index = BingeDayIndex(store.root)
    from phoofflineeeganalysis.interaction_events.store import InteractionStore

    interaction_path = InteractionStore(interaction_root).day_dir(day_date).joinpath("intervals.parquet")
    resolved_sqlite = None if detail_df is not None else resolve_iograph_sqlite_path(sqlite_path)
    resolved_csv_dirs = [] if detail_df is not None else resolve_iograph_csv_dirs(csv_dir)
    csv_stamp = "" if detail_df is not None else iograph_csv_source_stamp(resolved_csv_dirs, day_date)
    stamp = _source_stamp(xdf_paths, interaction_path if interaction_intervals_df is None else None, sqlite_path=resolved_sqlite, csv_stamp=csv_stamp)
    if detail_df is not None or interaction_intervals_df is not None:
        stamp = stamp + "|injected"
    previous = store.read_manifest(day_date)
    if not force and previous.get("source_stamp") == stamp and previous.get("status") == "computed":
        return BingeDayResult(day=day_key, status="computed", n_intervals=int(previous.get("n_intervals") or 0), n_minutes=float(previous.get("n_minutes") or 0), day_dir=store.day_dir(day_date), skipped=True)

    mouse = detail_df if detail_df is not None else load_iograph_detail_for_day(day_date, xdf_paths, sqlite_path=resolved_sqlite, csv_dirs=resolved_csv_dirs)
    focus = interaction_intervals_df if interaction_intervals_df is not None else load_interaction_intervals(day_date, root=interaction_root)
    epochs = classify_binge_epochs(mouse, interaction_intervals_df=focus)
    if len(mouse) == 0 and (focus is None or len(focus) == 0):
        status = "empty"
    else:
        status = "computed"
    day_dir = store.write_day(day_date, epochs, status=status, xdf_paths=list(xdf_paths), source_stamp=stamp)
    manifest = store.read_manifest(day_date)
    index.upsert(day_key, status=status, n_intervals=int(manifest.get("n_intervals") or 0), n_minutes=float(manifest.get("n_minutes") or 0), day_dir=str(day_dir))
    return BingeDayResult(day=day_key, status=status, n_intervals=int(manifest.get("n_intervals") or 0), n_minutes=float(manifest.get("n_minutes") or 0), day_dir=day_dir, skipped=False)
