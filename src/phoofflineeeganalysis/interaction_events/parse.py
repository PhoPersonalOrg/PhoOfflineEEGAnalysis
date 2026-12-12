"""Parse interaction-events ``.jsonl`` logs into a canonical events DataFrame.

Filename stems are local wall-clock (``interaction_%Y-%m-%d_%H-%M-%S`` plus optional ``_segNNN``).
``wall_clock_unix`` is POSIX seconds.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

import pandas as pd

_FILENAME_RE = re.compile(r"^interaction_(\d{4}-\d{2}-\d{2})_(\d{2}-\d{2}-\d{2})(?:_seg\d+)?$", re.IGNORECASE)

EVENT_COLUMNS: List[str] = [
    "event_type",
    "summary",
    "wall_clock_unix",
    "lsl_local_clock",
    "window_title",
    "control_name",
    "control_type",
    "path",
    "process_name",
    "hwnd",
    "source_path",
    "meta_json",
]

_CORE_KEYS = {
    "event_type",
    "summary",
    "wall_clock_unix",
    "lsl_local_clock",
    "window_title",
    "control_name",
    "control_type",
    "path",
    "process_name",
    "hwnd",
}


def filename_start_datetime(path: Union[str, Path]) -> Optional[datetime]:
    """Local wall-clock start encoded in an ``interaction_YYYY-MM-DD_HH-MM-SS`` stem, as an aware local datetime."""
    match = _FILENAME_RE.match(Path(path).stem)
    if match is None:
        return None
    naive = datetime.strptime(f"{match.group(1)}T{match.group(2)}", "%Y-%m-%dT%H-%M-%S")
    return naive.astimezone()


def peek_jsonl_span(path: Union[str, Path]) -> Tuple[Optional[float], Optional[float]]:
    """Return ``(first_wall_clock_unix, last_wall_clock_unix)`` without building a DataFrame."""
    first: Optional[float] = None
    last: Optional[float] = None
    file_path = Path(path)
    try:
        handle = file_path.open("r", encoding="utf-8", errors="replace")
    except OSError:
        return None, None
    with handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                obj = json.loads(text)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            raw = obj.get("wall_clock_unix")
            if raw is None:
                continue
            try:
                stamp = float(raw)
            except (TypeError, ValueError):
                continue
            if first is None:
                first = stamp
            last = stamp
        ## END for line in handle...

    return first, last


def unix_to_utc_datetime(stamp: Optional[float]) -> Optional[datetime]:
    if stamp is None:
        return None
    try:
        return datetime.fromtimestamp(float(stamp), tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def catalog_span_datetimes(path: Union[str, Path]) -> Tuple[Optional[datetime], Optional[datetime], Optional[float]]:
    """UTC start/end and duration for a JSONL log. Prefers ``wall_clock_unix``; falls back to the filename start."""
    first, last = peek_jsonl_span(path)
    start = unix_to_utc_datetime(first)
    end = unix_to_utc_datetime(last)
    if start is None:
        local_start = filename_start_datetime(path)
        if local_start is not None:
            start = local_start.astimezone(timezone.utc)
    duration: Optional[float] = None
    if first is not None and last is not None and last >= first:
        duration = float(last - first)
    return start, end, duration


def _row_from_obj(obj: Dict[str, Any], source_path: str) -> Dict[str, Any]:
    extra = {k: v for k, v in obj.items() if k not in _CORE_KEYS}
    try:
        wall = float(obj["wall_clock_unix"]) if obj.get("wall_clock_unix") is not None else None
    except (TypeError, ValueError):
        wall = None
    try:
        lsl = float(obj["lsl_local_clock"]) if obj.get("lsl_local_clock") is not None else None
    except (TypeError, ValueError):
        lsl = None
    hwnd = obj.get("hwnd")
    try:
        hwnd_i = int(hwnd) if hwnd is not None else None
    except (TypeError, ValueError):
        hwnd_i = None
    return {
        "event_type": str(obj.get("event_type") or ""),
        "summary": str(obj.get("summary") or ""),
        "wall_clock_unix": wall,
        "lsl_local_clock": lsl,
        "window_title": obj.get("window_title"),
        "control_name": obj.get("control_name"),
        "control_type": obj.get("control_type"),
        "path": obj.get("path"),
        "process_name": obj.get("process_name"),
        "hwnd": hwnd_i,
        "source_path": source_path,
        "meta_json": json.dumps(extra, default=str, sort_keys=True) if extra else "{}",
    }


def load_jsonl(paths: Union[str, Path, Sequence[Union[str, Path]]]) -> pd.DataFrame:
    """Load one or more JSONL logs into ``EVENT_COLUMNS``, sorted by ``wall_clock_unix``."""
    if isinstance(paths, (str, Path)):
        path_list: Iterable[Union[str, Path]] = [paths]
    else:
        path_list = list(paths)
    rows: List[Dict[str, Any]] = []
    for raw_path in path_list:
        file_path = Path(raw_path)
        source = str(file_path)
        try:
            handle = file_path.open("r", encoding="utf-8", errors="replace")
        except OSError:
            continue
        with handle:
            for line in handle:
                text = line.strip()
                if not text:
                    continue
                try:
                    obj = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict):
                    rows.append(_row_from_obj(obj, source))
            ## END for line in handle...
    ## END for raw_path in path_list...

    if not rows:
        df = pd.DataFrame({c: pd.Series(dtype="object") for c in EVENT_COLUMNS})
        df["wall_clock_unix"] = pd.Series(dtype="float64")
        df["lsl_local_clock"] = pd.Series(dtype="float64")
        return df[EVENT_COLUMNS]
    df = pd.DataFrame(rows)
    df = df.sort_values("wall_clock_unix", kind="stable", na_position="last").reset_index(drop=True)
    return df[EVENT_COLUMNS]


__all__ = [
    "EVENT_COLUMNS",
    "filename_start_datetime",
    "peek_jsonl_span",
    "unix_to_utc_datetime",
    "catalog_span_datetimes",
    "load_jsonl",
]
