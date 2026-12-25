"""Load IOGraph mouse samples from the SQLite database, CSV exports, and session XDF files."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Sequence, Union

import numpy as np
import pandas as pd

from phopymnehelper.iograph_data import IOGRAPH_SQLITE_FILENAME

_XDF_DEDUPE_S = 0.005
_DEFAULT_IOGRAPH_OUTPUT_DIRS = (
    Path(r"E:\Dropbox (Personal)\Databases\UnparsedData\IOGraphOutputs"),
    Path.home() / "Desktop" / "IOGraphOutputs",
)


def resolve_iograph_sqlite_path(explicit: Optional[Union[str, Path]] = None) -> Optional[Path]:
    """First existing database: explicit path, ``PHO_IOGRAPH_SQLITE``, then known output folders."""

    def _as_db(raw: Union[str, Path]) -> Optional[Path]:
        path = Path(raw).expanduser()
        if path.is_file():
            return path
        nested = path / IOGRAPH_SQLITE_FILENAME
        if path.is_dir() and nested.is_file():
            return nested
        return None

    if explicit not in (None, ""):
        return _as_db(explicit)
    env_file = os.environ.get("PHO_IOGRAPH_SQLITE", "").strip()
    if env_file:
        return _as_db(env_file)
    candidates: List[Path] = []
    env_dir = os.environ.get("PHO_IOGRAPH_OUTPUT_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir).expanduser() / IOGRAPH_SQLITE_FILENAME)
    for folder in _DEFAULT_IOGRAPH_OUTPUT_DIRS:
        candidates.append(folder / IOGRAPH_SQLITE_FILENAME)
    ## END for folder in _DEFAULT_IOGRAPH_OUTPUT_DIRS...

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    ## END for candidate in candidates...
    return None


def resolve_iograph_csv_dirs(explicit: Optional[Union[str, Path]] = None) -> List[Path]:
    """CSV folders: explicit path, ``PHO_IOGRAPH_CSV_DIR``, ``PHO_IOGRAPH_OUTPUT_DIR``, else every default folder that contains a CSV."""

    def _as_dir(raw: Union[str, Path]) -> Optional[Path]:
        path = Path(raw).expanduser()
        if path.is_dir():
            return path
        return None

    if explicit not in (None, ""):
        found = _as_dir(explicit)
        return [found] if found is not None else []
    for env_name in ("PHO_IOGRAPH_CSV_DIR", "PHO_IOGRAPH_OUTPUT_DIR"):
        raw = os.environ.get(env_name, "").strip()
        if raw:
            found = _as_dir(raw)
            return [found] if found is not None else []
    ## END for env_name in ("PHO_IOGRAPH_CSV_DIR", "PHO_IOGRAPH_OUTPUT_DIR")...

    found_dirs: List[Path] = []
    for folder in _DEFAULT_IOGRAPH_OUTPUT_DIRS:
        if folder.is_dir() and any(folder.glob("*.csv")):
            found_dirs.append(folder)
    ## END for folder in _DEFAULT_IOGRAPH_OUTPUT_DIRS...
    return found_dirs


def iograph_csv_source_stamp(directories: Sequence[Union[str, Path]], day) -> str:
    """Fingerprint of CSV exports whose filename window overlaps *day*."""
    parts: List[str] = []
    for raw_dir in directories:
        table = _overlapping_csv_table(Path(raw_dir), day)
        paths = table["file_path"].tolist() if "file_path" in table.columns else []
        for raw_path in paths:
            path = Path(str(raw_path))
            try:
                stat = path.stat()
                parts.append(f"{path.resolve()}|{stat.st_mtime_ns}|{stat.st_size}")
            except OSError:
                parts.append(str(path))
        ## END for raw_path in paths...
    ## END for raw_dir in directories...
    return "\n".join(parts)


def load_iograph_csv_detail_for_day(day, csv_dir: Union[str, Path]) -> pd.DataFrame:
    """CSV samples whose filename window overlaps *day*, clipped to that local day, as Unix ``t``."""
    from phoofflineeeganalysis.behavior_video.timeutils import DEFAULT_BEHAVIOR_TIMEZONE, local_day_bounds_unix
    from phopymnehelper.iograph_data import IOGraphProcessor

    table = _overlapping_csv_table(Path(csv_dir), day)
    empty = pd.DataFrame(columns=["t", "x", "y"])
    if table.empty:
        return IOGraphProcessor.ensure_kinematics_on_detail_df(empty)
    master, _ = IOGraphProcessor.build_master_df(table, output_csv=None, drop_na_coords=True)
    if master.empty or "sample_time" not in master.columns:
        return IOGraphProcessor.ensure_kinematics_on_detail_df(empty)
    start_unix, end_unix = local_day_bounds_unix(day)
    t = _naive_local_to_unix(master["sample_time"], DEFAULT_BEHAVIOR_TIMEZONE)
    mask = np.isfinite(t) & (t >= start_unix) & (t < end_unix)
    if not bool(mask.any()):
        return IOGraphProcessor.ensure_kinematics_on_detail_df(empty)
    detail = pd.DataFrame({"t": t[mask], "x": pd.to_numeric(master["x"], errors="coerce").to_numpy(dtype=float)[mask], "y": pd.to_numeric(master["y"], errors="coerce").to_numpy(dtype=float)[mask]})
    return IOGraphProcessor.ensure_kinematics_on_detail_df(detail.reset_index(drop=True))


def _overlapping_csv_table(directory: Path, day) -> pd.DataFrame:
    from phoofflineeeganalysis.behavior_video.timeutils import parse_day
    from phopymnehelper.iograph_data import IOGraphProcessor

    if not directory.is_dir():
        return pd.DataFrame()
    file_table, _ = IOGraphProcessor.scan_csv_directory(directory, output_csv=None, recursive=False)
    if file_table.empty or "parsed_filename_dt_start" not in file_table.columns:
        return file_table.iloc[0:0]
    day_date = parse_day(day)
    day_start = pd.Timestamp(datetime(day_date.year, day_date.month, day_date.day))
    day_end = day_start + pd.Timedelta(days=1)
    starts = pd.to_datetime(file_table["parsed_filename_dt_start"], errors="coerce")
    ends = pd.to_datetime(file_table["parsed_filename_dt_end"], errors="coerce")
    overlap = starts.notna() & ends.notna() & (starts < day_end) & (ends > day_start)
    return file_table.loc[overlap].reset_index(drop=True)


def _naive_local_to_unix(sample_time: pd.Series, tz_name: str) -> np.ndarray:
    localized = pd.to_datetime(sample_time, errors="coerce").dt.tz_localize(tz_name, ambiguous=True, nonexistent="shift_forward")
    return localized.astype("int64").to_numpy(dtype=float) / 1e9


def load_iograph_detail_for_day(day, xdf_paths: Sequence[Union[str, Path]], sqlite_path: Optional[Union[str, Path]] = None, csv_dir: Optional[Union[str, Path]] = None, csv_dirs: Optional[Sequence[Union[str, Path]]] = None) -> pd.DataFrame:
    """SQLite samples for the local day, then CSV samples, then XDF samples farther than 5 ms from an earlier source."""
    from phoofflineeeganalysis.behavior_video.timeutils import local_day_bounds_unix
    from phopymnehelper.iograph_data import IOGraphProcessor

    start_unix, end_unix = local_day_bounds_unix(day)
    sqlite_df = pd.DataFrame(columns=["t", "x", "y"])
    path = Path(sqlite_path) if sqlite_path not in (None, "") else None
    if path is not None and path.is_file():
        sqlite_df = IOGraphProcessor.sqlite_detail_df(path, t_start_us=int(round(start_unix * 1_000_000)), t_end_us=int(round(end_unix * 1_000_000)))
    directories: List[Path] = []
    if csv_dirs:
        directories.extend(Path(raw) for raw in csv_dirs)
    elif csv_dir not in (None, ""):
        directories.append(Path(csv_dir))
    csv_df = pd.DataFrame(columns=["t", "x", "y"])
    for directory in directories:
        csv_df = merge_iograph_detail_frames(csv_df, load_iograph_csv_detail_for_day(day, directory))
    ## END for directory in directories...
    xdf_df = load_iograph_detail_from_xdfs(xdf_paths)
    return merge_iograph_detail_frames(merge_iograph_detail_frames(sqlite_df, csv_df), xdf_df)


def merge_iograph_detail_frames(sqlite_df: Optional[pd.DataFrame], xdf_df: Optional[pd.DataFrame]) -> pd.DataFrame:
    """Keep every SQLite sample and XDF samples farther than 5 ms from the nearest SQLite sample."""
    from phopymnehelper.iograph_data import IOGraphProcessor

    sqlite_df = sqlite_df if isinstance(sqlite_df, pd.DataFrame) else pd.DataFrame(columns=["t", "x", "y"])
    xdf_df = xdf_df if isinstance(xdf_df, pd.DataFrame) else pd.DataFrame(columns=["t", "x", "y"])
    if len(sqlite_df) == 0 and len(xdf_df) == 0:
        return IOGraphProcessor.ensure_kinematics_on_detail_df(pd.DataFrame(columns=["t", "x", "y"]))
    if len(sqlite_df) == 0:
        return xdf_df
    if len(xdf_df) == 0:
        return sqlite_df
    sqlite_t = pd.to_numeric(sqlite_df["t"], errors="coerce").to_numpy(dtype=float)
    sqlite_t = np.sort(sqlite_t[np.isfinite(sqlite_t)])
    extra = xdf_df
    if sqlite_t.size:
        xdf_t = pd.to_numeric(xdf_df["t"], errors="coerce").to_numpy(dtype=float)
        idx = np.searchsorted(sqlite_t, np.nan_to_num(xdf_t, nan=0.0))
        left = np.clip(idx - 1, 0, len(sqlite_t) - 1)
        right = np.clip(idx, 0, len(sqlite_t) - 1)
        nearest = np.minimum(np.abs(xdf_t - sqlite_t[left]), np.abs(xdf_t - sqlite_t[right]))
        keep = np.isfinite(xdf_t) & (nearest > _XDF_DEDUPE_S)
        extra = xdf_df.loc[keep]
    base = pd.concat([sqlite_df.loc[:, ["t", "x", "y"]], extra.loc[:, ["t", "x", "y"]]], ignore_index=True)
    base = base.sort_values("t", kind="stable").reset_index(drop=True)
    return IOGraphProcessor.ensure_kinematics_on_detail_df(base)


def load_iograph_detail_from_xdfs(xdf_paths: Sequence[Union[str, Path]]) -> pd.DataFrame:
    """Concatenate IOGraph_Mouse ``t,x,y`` (unix seconds) across XDF files."""
    frames: List[pd.DataFrame] = []
    for raw_path in xdf_paths:
        path = Path(raw_path)
        if not path.is_file():
            continue
        frame = _load_one(path)
        if frame is not None and len(frame):
            frames.append(frame)
    ## END for raw_path in xdf_paths...

    if not frames:
        return pd.DataFrame(columns=["t", "x", "y"])
    out = pd.concat(frames, ignore_index=True).sort_values("t", kind="stable").reset_index(drop=True)
    from phopymnehelper.iograph_data import IOGraphProcessor

    return IOGraphProcessor.ensure_kinematics_on_detail_df(out)


def _scalar(value) -> str:
    if isinstance(value, (list, tuple)) and value:
        return str(value[0])
    return "" if value is None else str(value)


def _load_one(path: Path) -> Optional[pd.DataFrame]:
    import pyxdf
    from phopylslhelper.easy_time_sync import lsl_stream_timestamps_to_unix_seconds
    from phopymnehelper.xdf_files import LabRecorderXDF

    streams, header = pyxdf.load_xdf(str(path), synchronize_clocks=False, verbose=False)
    ref_dt = LabRecorderXDF.get_reference_datetime_from_xdf_header(header if isinstance(header, dict) else {})
    parts: List[pd.DataFrame] = []
    for stream in streams or []:
        info = stream.get("info") or {}
        name = _scalar(info.get("name"))
        stream_type = _scalar(info.get("type"))
        if not LabRecorderXDF._is_iograph_stream(stream_type, name):
            continue
        series = np.asarray(stream.get("time_series"))
        stamps = np.asarray(stream.get("time_stamps"), dtype=float)
        if series.ndim != 2 or series.shape[0] == 0 or series.shape[0] != len(stamps):
            continue
        unix = np.asarray(lsl_stream_timestamps_to_unix_seconds(stream, stamps, fallback_reference_datetime=ref_dt), dtype=float)
        cols = ["x", "y"] if series.shape[1] >= 2 else [f"c{i}" for i in range(series.shape[1])]
        frame = pd.DataFrame(series[:, : len(cols)], columns=cols)
        frame["t"] = unix
        if {"x", "y"}.issubset(frame.columns):
            parts.append(frame[["t", "x", "y"]])
    ## END for stream in streams...

    if not parts:
        return None
    return pd.concat(parts, ignore_index=True)
