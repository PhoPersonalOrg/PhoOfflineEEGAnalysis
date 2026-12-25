"""On-disk binge epoch results.

    <root>/days/<YYYY-MM-DD>/intervals.parquet
    <root>/days/<YYYY-MM-DD>/manifest.json
    <root>/binge_days.sqlite
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Union

import pandas as pd

from phoofflineeeganalysis.behavior_video.timeutils import parse_day

EPOCH_COLUMNS = ["start_t", "stop_t", "label", "comment"]


def default_binge_output_root() -> Path:
    from phoofflineeeganalysis.offline_data_manager.app_paths import default_repo_root

    return default_repo_root().joinpath("output", "binge_epochs")


def empty_epochs_df() -> pd.DataFrame:
    return pd.DataFrame(columns=EPOCH_COLUMNS)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class BingeEpochStore:
    def __init__(self, root: Optional[Union[str, Path]] = None):
        self.root = Path(root) if root else default_binge_output_root()


    def day_dir(self, day: Any) -> Path:
        return self.root.joinpath("days", parse_day(day).isoformat())


    def intervals_path(self, day: Any) -> Path:
        return self.day_dir(day).joinpath("intervals.parquet")


    def manifest_path(self, day: Any) -> Path:
        return self.day_dir(day).joinpath("manifest.json")


    def read_manifest(self, day: Any) -> Dict[str, Any]:
        path = self.manifest_path(day)
        if not path.is_file():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}


    def load_intervals(self, day: Any) -> pd.DataFrame:
        path = self.intervals_path(day)
        if not path.is_file():
            return empty_epochs_df()
        df = pd.read_parquet(path)
        for col in EPOCH_COLUMNS:
            if col not in df.columns:
                df[col] = "" if col in {"label", "comment"} else pd.NA
        return df[EPOCH_COLUMNS]


    def write_day(self, day: Any, epochs: pd.DataFrame, *, status: str, xdf_paths: list, source_stamp: str) -> Path:
        day_dir = self.day_dir(day)
        day_dir.mkdir(parents=True, exist_ok=True)
        frame = epochs if isinstance(epochs, pd.DataFrame) else empty_epochs_df()
        if len(frame) == 0:
            frame = empty_epochs_df()
        else:
            frame = frame.loc[:, [c for c in EPOCH_COLUMNS if c in frame.columns]].copy()
            for col in EPOCH_COLUMNS:
                if col not in frame.columns:
                    frame[col] = "" if col in {"label", "comment"} else pd.NA
            frame = frame[EPOCH_COLUMNS]
        frame.to_parquet(self.intervals_path(day), index=False)
        minutes = 0.0
        if len(frame) and {"start_t", "stop_t"}.issubset(frame.columns):
            minutes = float(((pd.to_numeric(frame["stop_t"], errors="coerce") - pd.to_numeric(frame["start_t"], errors="coerce")) / 60.0).clip(lower=0).sum())
        manifest = {
            "day": parse_day(day).isoformat(),
            "status": status,
            "n_intervals": int(len(frame)),
            "n_minutes": minutes,
            "xdf_paths": [str(p) for p in xdf_paths],
            "source_stamp": source_stamp,
            "updated_at": _utc_now_iso(),
        }
        self.manifest_path(day).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return day_dir


class BingeDayIndex:
    """SQLite index of per-day binge summaries for the month calendar."""

    def __init__(self, root: Optional[Union[str, Path]] = None):
        self.root = Path(root) if root else default_binge_output_root()
        self.db_path = self.root.joinpath("binge_days.sqlite")
        self.root.mkdir(parents=True, exist_ok=True)
        self._init_schema()


    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn


    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS binge_days (
                    day TEXT PRIMARY KEY,
                    status TEXT,
                    n_intervals INTEGER NOT NULL DEFAULT 0,
                    n_minutes REAL NOT NULL DEFAULT 0,
                    day_dir TEXT,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()


    def upsert(self, day: str, *, status: str, n_intervals: int, n_minutes: float, day_dir: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO binge_days (day, status, n_intervals, n_minutes, day_dir, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(day) DO UPDATE SET
                    status=excluded.status,
                    n_intervals=excluded.n_intervals,
                    n_minutes=excluded.n_minutes,
                    day_dir=excluded.day_dir,
                    updated_at=excluded.updated_at
                """,
                (day, status, int(n_intervals), float(n_minutes), day_dir, _utc_now_iso()),
            )
            conn.commit()


    def load_calendar_dataframe(self) -> pd.DataFrame:
        if not self.db_path.is_file():
            return pd.DataFrame(columns=["day", "status", "n_intervals", "n_minutes", "day_dir", "recording_day_date"])
        with self._connect() as conn:
            df = pd.read_sql_query("SELECT day, status, n_intervals, n_minutes, day_dir, updated_at FROM binge_days", conn)
        if len(df) == 0:
            df["recording_day_date"] = pd.Series(dtype="datetime64[ns, UTC]")
            return df
        df["recording_day_date"] = pd.to_datetime(df["day"], utc=True, errors="coerce")
        return df
