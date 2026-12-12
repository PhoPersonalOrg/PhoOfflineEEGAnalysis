"""SessionCatalog-backed cohort selection helpers."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import List, Optional, Sequence, Tuple, Union
from zoneinfo import ZoneInfo

import pandas as pd

from phoofflineeeganalysis.analysis.cross_session.protocol import DEFAULT_TIMEZONE
from phoofflineeeganalysis.offline_data_manager.session_catalog import SessionCatalog


def _as_local_date(value, timezone_name: str) -> Optional[date]:
    if value is None or value is pd.NaT or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo("UTC"))
        return dt.astimezone(ZoneInfo(timezone_name)).date()
    try:
        ts = pd.to_datetime(value, utc=True, errors="coerce")
        if pd.isna(ts):
            return None
        return ts.to_pydatetime().astimezone(ZoneInfo(timezone_name)).date()
    except Exception:
        return None


def sessions_frame_with_local_dates(catalog: SessionCatalog, *, timezone_name: str = DEFAULT_TIMEZONE) -> pd.DataFrame:
    """Return catalog sessions with ``local_date``, ``weekday``, ``weekday_name`` columns."""
    df = catalog.load_sessions_dataframe()
    if df.empty:
        return df
    local_dates: List[Optional[str]] = []
    weekdays: List[Optional[int]] = []
    weekday_names: List[Optional[str]] = []
    tz = ZoneInfo(timezone_name)
    for _, row in df.iterrows():
        d = _as_local_date(row.get("recording_datetime"), timezone_name)
        if d is None:
            local_dates.append(None)
            weekdays.append(None)
            weekday_names.append(None)
            continue
        local_dates.append(d.strftime("%Y-%m-%d"))
        weekdays.append(d.weekday())
        weekday_names.append(datetime(d.year, d.month, d.day, tzinfo=tz).strftime("%A"))
    ## END for _, row in df.iterrows()...

    out = df.copy()
    out["local_date"] = local_dates
    out["weekday"] = weekdays
    out["weekday_name"] = weekday_names
    return out


def list_sessions_in_local_window(catalog: SessionCatalog, *, start_local: Optional[date] = None, end_local: Optional[date] = None, weekdays: Optional[Sequence[int]] = None, timezone_name: str = DEFAULT_TIMEZONE, xdf_paths: Optional[Sequence[Union[str, Path]]] = None) -> List[Path]:
    """Return XDF paths in the catalog matching an optional local-date / weekday / allowlist filter."""
    if xdf_paths is not None:
        allow = {str(Path(p).resolve()) for p in xdf_paths}
    else:
        allow = None

    df = sessions_frame_with_local_dates(catalog, timezone_name=timezone_name)
    if df.empty:
        return []

    mask = pd.Series([True] * len(df), index=df.index)
    if allow is not None:
        resolved = df["xdf_path"].map(lambda p: str(Path(p).resolve()) if pd.notna(p) else "")
        mask &= resolved.isin(allow)
    if start_local is not None or end_local is not None or weekdays is not None:
        mask &= df["local_date"].notna()
        if start_local is not None:
            mask &= df["local_date"] >= start_local.strftime("%Y-%m-%d")
        if end_local is not None:
            mask &= df["local_date"] <= end_local.strftime("%Y-%m-%d")
        if weekdays is not None:
            wd_set = set(int(w) for w in weekdays)
            mask &= df["weekday"].isin(wd_set)
    ## END if start_local...

    paths: List[Path] = []
    for raw in df.loc[mask, "xdf_path"].tolist():
        if raw:
            paths.append(Path(str(raw)))
    ## END for raw in df.loc[mask, "xdf_path"].tolist()...

    return paths


def add_list_sessions_helper_to_catalog() -> None:
    """No-op placeholder kept for API discoverability; use ``list_sessions_in_local_window``."""
    return None


__all__ = [
    "sessions_frame_with_local_dates",
    "list_sessions_in_local_window",
    "add_list_sessions_helper_to_catalog",
]
