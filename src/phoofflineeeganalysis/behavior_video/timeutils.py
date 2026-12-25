"""Timezone helpers: catalog datetimes are naive *local* wall-clock times; outputs are UTC."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional, Tuple

import pandas as pd

DEFAULT_BEHAVIOR_TIMEZONE = "America/Los_Angeles"


def to_utc_timestamp(value: Any, naive_tz: Optional[str] = DEFAULT_BEHAVIOR_TIMEZONE) -> Optional[pd.Timestamp]:
    """Return a tz-aware UTC ``pd.Timestamp`` for *value* (naive values are localized in *naive_tz*)."""
    if value is None:
        return None
    try:
        ts = pd.Timestamp(value)
    except (TypeError, ValueError):
        return None
    if pd.isna(ts):
        return None
    if ts.tzinfo is None:
        if naive_tz in (None, "", "utc", "UTC"):
            ts = ts.tz_localize("UTC")
        elif naive_tz == "local":
            ts = pd.Timestamp(ts.to_pydatetime().astimezone()).tz_convert("UTC")
        else:
            ts = ts.tz_localize(naive_tz, ambiguous=True, nonexistent="shift_forward")
    return ts.tz_convert("UTC")


def to_unix(value: Any, naive_tz: Optional[str] = DEFAULT_BEHAVIOR_TIMEZONE) -> Optional[float]:
    ts = to_utc_timestamp(value, naive_tz=naive_tz)
    if ts is None:
        return None
    return float(ts.value) / 1e9


def unix_to_utc(t_unix: Any) -> pd.Series:
    """Vectorized float unix seconds -> tz-aware UTC datetimes."""
    return pd.to_datetime(pd.Series(t_unix, dtype="float64") * 1e9, utc=True)


def local_day_bounds_unix(day: Any, tz_name: str = DEFAULT_BEHAVIOR_TIMEZONE) -> Tuple[float, float]:
    """Return ``(start_unix, end_unix)`` of local calendar *day* in *tz_name*."""
    d = parse_day(day)
    start = pd.Timestamp(datetime(d.year, d.month, d.day)).tz_localize(tz_name, ambiguous=True, nonexistent="shift_forward")
    nxt = d + timedelta(days=1)
    end = pd.Timestamp(datetime(nxt.year, nxt.month, nxt.day)).tz_localize(tz_name, ambiguous=True, nonexistent="shift_forward")
    return float(start.value) / 1e9, float(end.value) / 1e9


def parse_day(day: Any) -> date:
    if isinstance(day, datetime):
        return day.date()
    if isinstance(day, date):
        return day
    if isinstance(day, pd.Timestamp):
        return day.date()
    return datetime.strptime(str(day).strip()[:10], "%Y-%m-%d").date()


def local_days_spanned(start_unix: float, end_unix: float, tz_name: str = DEFAULT_BEHAVIOR_TIMEZONE) -> list:
    """Local calendar days touched by ``[start_unix, end_unix]``."""
    start_local = pd.Timestamp(start_unix * 1e9, tz="UTC").tz_convert(tz_name).date()
    end_local = pd.Timestamp(max(start_unix, end_unix - 1e-3) * 1e9, tz="UTC").tz_convert(tz_name).date()
    days = []
    cur = start_local
    while cur <= end_local:
        days.append(cur)
        cur = cur + timedelta(days=1)
    return days


def utc_now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


__all__ = ["DEFAULT_BEHAVIOR_TIMEZONE", "to_utc_timestamp", "to_unix", "unix_to_utc", "local_day_bounds_unix", "parse_day", "local_days_spanned", "utc_now_iso"]
