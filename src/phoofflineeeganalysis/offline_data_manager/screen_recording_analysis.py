"""Run the PhoPyMNEHelper screen-recording computation graph over ddagrab desktop ``ScreenRecordings`` rows.

Files are grouped by local calendar day and monitor index (``_mon<N>`` in the filename, e.g. ddagrab's
``2026-06-22_18-56-18_mon0.mkv``), and each group is one cached graph run. Older ShareX / H: / F: screen
captures stay cataloged for playback but are excluded from analysis.

Usage:
    from phoofflineeeganalysis.offline_data_manager.media_catalog import MediaCatalog
    from phoofflineeeganalysis.offline_data_manager.screen_recording_analysis import run_screen_analyses

    catalog = MediaCatalog(r"output/video_catalog.sqlite")
    results_by_group = run_screen_analyses(catalog, days=["2026-06-22"])
    for (day, monitor), results in results_by_group.items():
        print(day, monitor, results['screen_idle']['summary'])
"""

from __future__ import annotations

import logging
import re
from datetime import date
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Tuple, Union

import pandas as pd

from phoofflineeeganalysis.offline_data_manager.media_catalog import MediaCatalog
from phoofflineeeganalysis.offline_data_manager.video_ingest_helpers import localize_naive_filename_datetime

logger = logging.getLogger(__name__)

SCREEN_RECORDINGS_CATEGORY = "ScreenRecordings"
_MONITOR_RE = re.compile(r"_mon(\d+)", re.IGNORECASE)
DDAGRAB_DESKTOP_FILENAME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}_mon\d+\.mkv$", re.IGNORECASE)


def is_ddagrab_desktop_filename(name: Union[str, Path, None]) -> bool:
    """True for continuous_video_recorder ddagrab desktop MKVs (``YYYY-MM-DD_HH-MM-SS_monN.mkv``)."""
    if name is None:
        return False
    return bool(DDAGRAB_DESKTOP_FILENAME_RE.match(Path(str(name)).name))


def screen_videos_df_from_catalog(catalog: MediaCatalog, days: Optional[Iterable[Union[str, date]]] = None, include_duplicates: bool = False) -> pd.DataFrame:
    """Return catalog ddagrab ``ScreenRecordings`` rows with ``video_file_path``, UTC ``video_start_datetime``, ``video_duration``, ``local_day`` and ``monitor``."""
    df = catalog.load_videos_df(parse_datetimes=False)
    empty_cols = ["video_file_path", "video_start_datetime", "video_duration", "local_day", "monitor"]
    if df.empty:
        return pd.DataFrame(columns=empty_cols)
    df = df[(df["category"].astype(str) == SCREEN_RECORDINGS_CATEGORY) & (df["media_kind"].astype(str) == "video")].copy()
    if not include_duplicates and "is_duplicate" in df.columns:
        df = df[~df["is_duplicate"].astype(bool)]
    df = df[df["filename"].map(is_ddagrab_desktop_filename)].copy()
    if df.empty:
        return pd.DataFrame(columns=empty_cols)
    df["video_start_datetime"] = [localize_naive_filename_datetime(v) for v in df["start_datetime"]]
    df = df[df["video_start_datetime"].notna()].copy()
    df["video_file_path"] = df["video_path"].astype(str)
    df["video_duration"] = pd.to_numeric(df["duration_sec"], errors="coerce")
    df["local_day"] = [pd.Timestamp(dt).to_pydatetime().astimezone().date() for dt in df["video_start_datetime"]]
    df["monitor"] = [int(m.group(1)) if (m := _MONITOR_RE.search(str(name))) else -1 for name in df["filename"]]
    if days is not None:
        wanted = {d if isinstance(d, date) else date.fromisoformat(str(d)) for d in days}
        df = df[df["local_day"].isin(wanted)]
    return df.sort_values("video_start_datetime", kind="stable").reset_index(drop=True)


def run_screen_analyses(catalog: MediaCatalog, days: Optional[Iterable[Union[str, date]]] = None, cache_dir: Optional[Union[str, Path]] = None, goals: Optional[Sequence[str]] = None, params_by_node: Optional[Mapping[str, Mapping[str, Any]]] = None, include_duplicates: bool = False, use_cache: bool = True) -> Dict[Tuple[date, int], Dict[str, Any]]:
    """Run the screen-recording graph once per ``(local_day, monitor)`` group; returns graph outputs keyed by group (``monitor`` = -1 when unknown).

    ``cache_dir`` defaults to ``<catalog db folder>/screen_recording_cache``.
    """
    from phopymnehelper.analysis.computations.cache import DiskComputationCache
    from phopymnehelper.analysis.computations.specific.screen_recording import ScreenRecordingRegistryHelper

    videos_df = screen_videos_df_from_catalog(catalog, days=days, include_duplicates=include_duplicates)
    cache_root = Path(cache_dir) if cache_dir is not None else (Path(catalog.db_path).parent / "screen_recording_cache")
    cache = DiskComputationCache(cache_root) if use_cache else None
    out: Dict[Tuple[date, int], Dict[str, Any]] = {}
    for (a_day, a_monitor), group_df in videos_df.groupby(["local_day", "monitor"], sort=True):
        try:
            out[(a_day, int(a_monitor))] = ScreenRecordingRegistryHelper.run_screen_recording_graph(group_df, goals=goals, cache=cache, use_cache=use_cache, params_by_node=params_by_node)
        except Exception as exc:
            logger.warning("Screen-recording analysis failed for day=%s monitor=%s (%d files): %s", a_day, a_monitor, len(group_df), exc)
    ## END for (a_day, a_monitor), group_df in videos_df.groupby(...)...

    return out


__all__ = ["SCREEN_RECORDINGS_CATEGORY", "DDAGRAB_DESKTOP_FILENAME_RE", "is_ddagrab_desktop_filename", "screen_videos_df_from_catalog", "run_screen_analyses"]
