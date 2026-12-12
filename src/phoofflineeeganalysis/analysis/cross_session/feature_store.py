"""Durable per-session scalar feature store (replaces CSV-glob merges)."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Union

import pandas as pd

from phoofflineeeganalysis.analysis.cross_session.protocol import SESSION_SUMMARY_FEATURE_SET
from phoofflineeeganalysis.offline_data_manager.app_paths import DEFAULT_PICKLED_DATA_PATH, AppPaths

_CREATE_SQL = """
CREATE TABLE IF NOT EXISTS session_feature_rows (
    xdf_path TEXT NOT NULL,
    feature_set_id TEXT NOT NULL,
    cache_key_hex TEXT NOT NULL,
    params_digest TEXT,
    computed_at TEXT NOT NULL,
    scalars_json TEXT NOT NULL,
    PRIMARY KEY (xdf_path, feature_set_id, cache_key_hex)
);
CREATE INDEX IF NOT EXISTS idx_sfr_path_set ON session_feature_rows(xdf_path, feature_set_id);
CREATE INDEX IF NOT EXISTS idx_sfr_set ON session_feature_rows(feature_set_id);
CREATE TABLE IF NOT EXISTS backfilled_csvs (
    csv_path TEXT NOT NULL,
    feature_set_id TEXT NOT NULL,
    csv_mtime REAL NOT NULL,
    PRIMARY KEY (csv_path, feature_set_id)
);
"""

FILENAME_KEY_PREFIX = "filename://"

# Identifier / bookkeeping columns preserved when flattening summary rows.
_IDENTITY_KEYS = (
    "xdf_path",
    "xdf_filename",
    "meas_date",
    "meas_date_utc",
    "meas_date_local",
    "local_date",
    "weekday",
    "weekday_name",
    "duration_s",
    "sfreq_hz",
    "n_channels",
    "session_idx",
)


def default_feature_store_path(paths: Optional[AppPaths] = None) -> Path:
    if paths is not None:
        root = paths.resolved_pickled_data_path()
    else:
        root = Path(DEFAULT_PICKLED_DATA_PATH)
    out = root.joinpath("computation_cache", "session_features.sqlite")
    out.parent.mkdir(parents=True, exist_ok=True)
    return out


def _utc_now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def _norm_path(path: Union[str, Path]) -> str:
    s = str(path)
    if s.startswith(FILENAME_KEY_PREFIX):
        return s
    return str(Path(path).resolve())


def is_filename_key(path: Any) -> bool:
    return str(path).startswith(FILENAME_KEY_PREFIX)


def session_dedup_key(xdf_path: Any, meas_date: Any) -> str:
    """Filename-only keys (CSV backfill) are not unique (e.g. every FlutterEpocEEG file is ``recording.xdf``), so disambiguate them by meas_date."""
    if is_filename_key(xdf_path):
        return f"{xdf_path}|{'' if meas_date is None or (isinstance(meas_date, float) and pd.isna(meas_date)) else meas_date}"
    return str(xdf_path)


class SessionFeatureStore:
    """SQLite store of per-session scalar feature rows keyed by cache_key_hex."""

    def __init__(self, db_path: Optional[Union[str, Path]] = None, *, paths: Optional[AppPaths] = None):
        self.db_path = Path(db_path) if db_path is not None else default_feature_store_path(paths)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._ensure_schema()


    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn


    def _ensure_schema(self) -> None:
        with self._lock:
            with self._connect() as conn:
                conn.executescript(_CREATE_SQL)
                # Repair rows whose synthetic filename:// key was resolved against the cwd by older versions.
                bad = conn.execute("SELECT rowid, xdf_path FROM session_feature_rows WHERE xdf_path LIKE ? AND xdf_path NOT LIKE ?", ("%filename:%", f"{FILENAME_KEY_PREFIX}%")).fetchall()
                for rowid, bad_path in bad:
                    fixed = FILENAME_KEY_PREFIX + Path(str(bad_path)).name
                    conn.execute("UPDATE OR REPLACE session_feature_rows SET xdf_path = ? WHERE rowid = ?", (fixed, rowid))
                ## END for rowid, bad_path in bad...


    def upsert_row(self, *, xdf_path: Union[str, Path], feature_set_id: str = SESSION_SUMMARY_FEATURE_SET, cache_key_hex: str, scalars: Mapping[str, Any], params_digest: Optional[str] = None, computed_at: Optional[str] = None) -> None:
        path_str = _norm_path(xdf_path)
        payload = {k: (None if (isinstance(v, float) and pd.isna(v)) else v) for k, v in dict(scalars).items()}
        # Always keep path identity in the blob for easier debugging / reloads.
        payload.setdefault("xdf_path", path_str)
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO session_feature_rows (xdf_path, feature_set_id, cache_key_hex, params_digest, computed_at, scalars_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(xdf_path, feature_set_id, cache_key_hex) DO UPDATE SET
                        params_digest = excluded.params_digest,
                        computed_at = excluded.computed_at,
                        scalars_json = excluded.scalars_json
                    """,
                    (path_str, str(feature_set_id), str(cache_key_hex), params_digest, computed_at or _utc_now_iso(), json.dumps(payload, sort_keys=True, default=str)),
                )


    def upsert_summary_row(self, row: Mapping[str, Any], *, xdf_path: Optional[Union[str, Path]] = None, cache_key_hex: Optional[str] = None, feature_set_id: str = SESSION_SUMMARY_FEATURE_SET, params_digest: Optional[str] = None) -> None:
        """Upsert from a session_summaries-style dict. Uses xdf_filename as fallback key material when cache_key missing."""
        path = xdf_path or row.get("xdf_path")
        if path is not None and (isinstance(path, float) or str(path).strip() == ""):
            path = None  # NaN/blank when CSVs with and without an xdf_path column are concatenated
        if path is None and row.get("xdf_filename"):
            # CSV backfill often only has filename; store under a synthetic key.
            path = f"{FILENAME_KEY_PREFIX}{row.get('xdf_filename')}"
        if path is None:
            raise ValueError("upsert_summary_row requires xdf_path or xdf_filename")
        key = cache_key_hex or str(row.get("cache_key_hex") or row.get("_cache_key_hex") or f"summary:{row.get('xdf_filename') or path}:{row.get('meas_date') or ''}")
        self.upsert_row(xdf_path=path, feature_set_id=feature_set_id, cache_key_hex=key, scalars=row, params_digest=params_digest)


    def list_rows(self, *, feature_set_id: str = SESSION_SUMMARY_FEATURE_SET, xdf_paths: Optional[Sequence[Union[str, Path]]] = None) -> pd.DataFrame:
        with self._lock:
            with self._connect() as conn:
                if xdf_paths is None:
                    df = pd.read_sql_query("SELECT * FROM session_feature_rows WHERE feature_set_id = ? ORDER BY xdf_path, computed_at", conn, params=(str(feature_set_id),))
                else:
                    norms = [_norm_path(p) for p in xdf_paths]
                    if not norms:
                        return pd.DataFrame(columns=["xdf_path", "feature_set_id", "cache_key_hex", "params_digest", "computed_at", "scalars_json"])
                    placeholders = ",".join("?" for _ in norms)
                    df = pd.read_sql_query(
                        f"SELECT * FROM session_feature_rows WHERE feature_set_id = ? AND xdf_path IN ({placeholders}) ORDER BY xdf_path, computed_at",
                        conn,
                        params=(str(feature_set_id), *norms),
                    )
        return df


    def load_frame(self, *, feature_set_id: str = SESSION_SUMMARY_FEATURE_SET, xdf_paths: Optional[Sequence[Union[str, Path]]] = None, preferred_cache_keys: Optional[Mapping[str, str]] = None, keep: str = "last") -> pd.DataFrame:
        """Flatten scalar JSON into a DataFrame; dedup by xdf_path.

        If *preferred_cache_keys* maps xdf_path -> cache_key_hex, prefer matching rows; otherwise keep newest (*keep*='last').
        """
        raw = self.list_rows(feature_set_id=feature_set_id, xdf_paths=xdf_paths)
        if raw.empty:
            return pd.DataFrame()
        records: List[Dict[str, Any]] = []
        for _, row in raw.iterrows():
            try:
                scalars = json.loads(row["scalars_json"] or "{}")
            except Exception:
                scalars = {}
            rec = dict(scalars)
            rec["_xdf_path"] = row["xdf_path"]
            rec["_feature_set_id"] = row["feature_set_id"]
            rec["_cache_key_hex"] = row["cache_key_hex"]
            rec["_params_digest"] = row["params_digest"]
            rec["_computed_at"] = row["computed_at"]
            if "xdf_path" not in rec:
                rec["xdf_path"] = row["xdf_path"]
            records.append(rec)
        ## END for _, row in raw.iterrows()...

        df = pd.DataFrame.from_records(records)
        if df.empty:
            return df
        meas_col = df["meas_date"] if "meas_date" in df.columns else pd.Series([None] * len(df), index=df.index)
        df["_session_key"] = [session_dedup_key(p, m) for p, m in zip(df["_xdf_path"], meas_col)]

        if preferred_cache_keys:
            preferred_rows: List[pd.Series] = []
            leftover_idx = []
            for path, group in df.groupby("_xdf_path", sort=False):
                want = preferred_cache_keys.get(str(Path(path).resolve()), preferred_cache_keys.get(str(path)))
                if want is not None:
                    hit = group.loc[group["_cache_key_hex"] == want]
                    if not hit.empty:
                        preferred_rows.append(hit.iloc[-1])
                        continue
                leftover_idx.extend(group.index.tolist())
            ## END for path, group in df.groupby("_xdf_path", sort=False)...

            if preferred_rows:
                preferred_df = pd.DataFrame(preferred_rows)
            else:
                preferred_df = pd.DataFrame(columns=df.columns)
            rest = df.loc[leftover_idx] if leftover_idx else pd.DataFrame(columns=df.columns)
            if not rest.empty:
                rest = rest.sort_values("_computed_at", kind="stable").drop_duplicates("_session_key", keep=keep)
            if preferred_df.empty:
                return rest.reset_index(drop=True)
            if rest.empty:
                return preferred_df.reset_index(drop=True)
            # Prefer preferred rows; fill gaps from rest
            have = set(preferred_df["_xdf_path"].tolist())
            rest = rest.loc[~rest["_xdf_path"].isin(have)]
            return pd.concat([preferred_df, rest], ignore_index=True)

        return df.sort_values("_computed_at", kind="stable").drop_duplicates("_session_key", keep=keep).reset_index(drop=True)


    def backfill_from_summary_csvs(self, csv_paths: Sequence[Union[str, Path]], *, feature_set_id: str = SESSION_SUMMARY_FEATURE_SET, only_changed: bool = True) -> int:
        """Ingest existing *session_summaries.csv exports. Newest CSV wins per (xdf_filename, meas_date). With *only_changed*, CSVs already ingested at the same mtime are skipped. Returns rows written."""
        with self._lock:
            with self._connect() as conn:
                seen = {str(r[0]): float(r[1]) for r in conn.execute("SELECT csv_path, csv_mtime FROM backfilled_csvs WHERE feature_set_id = ?", (str(feature_set_id),)).fetchall()}
        frames: List[pd.DataFrame] = []
        ingested: List[tuple] = []
        for csv_path in csv_paths:
            p = Path(csv_path)
            if not p.is_file():
                continue
            mtime = p.stat().st_mtime
            if only_changed and seen.get(str(p.resolve())) == mtime:
                continue
            ingested.append((str(p.resolve()), mtime))
            try:
                df = pd.read_csv(p)
            except pd.errors.EmptyDataError:
                continue
            df["_source_mtime"] = mtime
            df["_source_csv"] = str(p)
            frames.append(df)
        ## END for csv_path in csv_paths...

        n = 0
        if frames:
            all_df = pd.concat(frames, ignore_index=True)
            if "xdf_filename" in all_df.columns:
                subset = ["xdf_filename", "meas_date"] if "meas_date" in all_df.columns else ["xdf_filename"]
                all_df = all_df.sort_values("_source_mtime", kind="stable").drop_duplicates(subset=subset, keep="last")
            for _, row in all_df.iterrows():
                self.upsert_summary_row(row.to_dict(), feature_set_id=feature_set_id)
                n += 1
            ## END for _, row in all_df.iterrows()...

        if ingested:
            with self._lock:
                with self._connect() as conn:
                    conn.executemany("INSERT OR REPLACE INTO backfilled_csvs (csv_path, feature_set_id, csv_mtime) VALUES (?, ?, ?)", [(p, str(feature_set_id), m) for p, m in ingested])
        return n


__all__ = [
    "SESSION_SUMMARY_FEATURE_SET",
    "FILENAME_KEY_PREFIX",
    "is_filename_key",
    "session_dedup_key",
    "default_feature_store_path",
    "SessionFeatureStore",
]
