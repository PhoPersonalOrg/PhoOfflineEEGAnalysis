"""Durable SQLite catalog of recorded EEG sessions with stream-modality chips and source tracking."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Union

import pandas as pd
from phopymnehelper.historical_data import HistoricalData

from phoofflineeeganalysis.offline_data_manager.media_modalities import stream_names_to_chips

SESSION_STATUSES = ("discovered", "computing", "partial", "computed", "exported", "failed")

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sessions (
    xdf_path TEXT PRIMARY KEY,
    xdf_filename TEXT NOT NULL,
    xdf_mtime REAL,
    source_root TEXT,
    recording_datetime TEXT,
    recording_day_date TEXT,
    duration_sec REAL,
    first_timestamp_rel REAL,
    duration_rel REAL,
    status TEXT NOT NULL DEFAULT 'discovered',
    streams_json TEXT,
    fif_path TEXT,
    mat_path TEXT,
    cache_key_hex TEXT,
    params_json TEXT,
    computed_at TEXT,
    error TEXT,
    updated_at TEXT NOT NULL,
    routine_id TEXT,
    routine_name TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_day ON sessions(recording_day_date);
CREATE INDEX IF NOT EXISTS idx_sessions_status ON sessions(status);

CREATE TABLE IF NOT EXISTS session_computations (
    xdf_path TEXT NOT NULL,
    node_id TEXT NOT NULL,
    cache_key_hex TEXT NOT NULL,
    params_json TEXT,
    params_digest TEXT,
    node_version TEXT,
    protocol_version TEXT,
    dep_keys_json TEXT,
    computed_at TEXT NOT NULL,
    PRIMARY KEY (xdf_path, node_id, cache_key_hex)
);
CREATE INDEX IF NOT EXISTS idx_session_comps_path ON session_computations(xdf_path);
CREATE INDEX IF NOT EXISTS idx_session_comps_node ON session_computations(xdf_path, node_id);
"""


def _utc_now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def _norm_fs_str(path: Union[str, Path]) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(str(path))))


def _ensure_aware(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None or (isinstance(dt, float) and pd.isna(dt)):
        return None
    if isinstance(dt, pd.Timestamp):
        dt = dt.to_pydatetime()
    if not isinstance(dt, datetime):
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _datetime_to_iso(dt: Optional[datetime]) -> Optional[str]:
    aware = _ensure_aware(dt)
    return aware.isoformat() if aware is not None else None


def _iso_to_datetime(value: Optional[str]) -> Optional[datetime]:
    if value is None or value == "":
        return None
    try:
        return _ensure_aware(datetime.fromisoformat(value))
    except (TypeError, ValueError):
        return None


def _day_date_iso(dt: Optional[datetime]) -> Optional[str]:
    aware = _ensure_aware(dt)
    if aware is None:
        return None
    day = aware.replace(hour=0, minute=0, second=0, microsecond=0)
    return day.isoformat()


def _rel_fraction_of_day(dt: Optional[datetime]) -> Optional[float]:
    aware = _ensure_aware(dt)
    if aware is None:
        return None
    day_start = aware.replace(hour=0, minute=0, second=0, microsecond=0)
    return float((aware - day_start).total_seconds()) / (24.0 * 3600.0)


def _duration_rel_from_sec(duration_sec: Optional[float]) -> Optional[float]:
    if duration_sec is None or not pd.notna(duration_sec):
        return None
    try:
        return float(duration_sec) / (24.0 * 3600.0)
    except (TypeError, ValueError):
        return None


def _parse_streams_json(raw: Any) -> List[str]:
    if raw is None or (isinstance(raw, float) and pd.isna(raw)):
        return []
    if isinstance(raw, list):
        return [str(x) for x in raw if str(x)]
    text = str(raw).strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            return [str(x) for x in parsed if str(x)]
    except (TypeError, ValueError, json.JSONDecodeError):
        pass
    return []


def inspect_xdf_stream_chips(xdf_path: Union[str, Path]) -> List[str]:
    """Extract canonical stream chips (``EEG``, ``Motion``, ``CQ``, ``Markers``) from an XDF file."""
    path = Path(xdf_path)
    if not path.is_file():
        return []

    names: List[str] = []
    types: List[str] = []
    try:
        import pyxdf

        if hasattr(pyxdf, "resolve_streams"):
            infos = pyxdf.resolve_streams(str(path))
            for info in infos or []:
                if isinstance(info, dict):
                    if info.get("name"):
                        names.append(str(info["name"]))
                    if info.get("type"):
                        types.append(str(info["type"]))
            ## END for info in infos or []...

            if names or types:
                return stream_names_to_chips(names, types)
    except Exception:
        pass

    try:
        from phopymnehelper.xdf_files import LabRecorderXDF

        holder = LabRecorderXDF.init_basic_from_lab_recorder_xdf_file(path, debug_print=False)
        for stream in getattr(holder, "streams", None) or []:
            info = stream.get("info") if isinstance(stream, dict) else None
            if isinstance(info, dict):
                raw_name = info.get("name")
                if isinstance(raw_name, list) and raw_name:
                    names.append(str(raw_name[0]))
                elif raw_name:
                    names.append(str(raw_name))
                raw_type = info.get("type")
                if isinstance(raw_type, list) and raw_type:
                    types.append(str(raw_type[0]))
                elif raw_type:
                    types.append(str(raw_type))
        ## END for stream in getattr(holder, "streams", None) or []...
    except Exception:
        return []

    return stream_names_to_chips(names, types)


def default_catalog_path(pickled_data_path: Optional[Path] = None) -> Path:
    """Default SQLite path under PICKLED_COLLECTION/session_catalog/sessions.sqlite."""
    if pickled_data_path is None:
        from phoofflineeeganalysis.offline_data_manager.app_paths import resolve_default_pickled_data_path
        pickled_data_path = resolve_default_pickled_data_path(require_exists=False)
    root = Path(pickled_data_path).joinpath("session_catalog")
    root.mkdir(parents=True, exist_ok=True)
    return root.joinpath("sessions.sqlite")


class SessionCatalog:
    """Thread-safe SQLite catalog of XDF recording sessions."""

    def __init__(self, db_path: Union[str, Path]):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()


    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.DatabaseError:
            pass
        return conn


    def _init_schema(self) -> None:
        with self._lock:
            with self._connect() as conn:
                conn.executescript(_SCHEMA_SQL)
                cols = {row["name"] for row in conn.execute("PRAGMA table_info(sessions)").fetchall()}
                if "streams_json" not in cols:
                    conn.execute("ALTER TABLE sessions ADD COLUMN streams_json TEXT")
                if "source_root" not in cols:
                    conn.execute("ALTER TABLE sessions ADD COLUMN source_root TEXT")
                if "routine_id" not in cols:
                    conn.execute("ALTER TABLE sessions ADD COLUMN routine_id TEXT")
                if "routine_name" not in cols:
                    conn.execute("ALTER TABLE sessions ADD COLUMN routine_name TEXT")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_source_root ON sessions(source_root)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_routine ON sessions(routine_id)")
                conn.commit()


    def upsert_session(self, *, xdf_path: Union[str, Path], status: Optional[str] = None, xdf_mtime: Optional[float] = None,
                       source_root: Optional[Union[str, Path]] = None, recording_datetime: Optional[datetime] = None, duration_sec: Optional[float] = None,
                       first_timestamp_rel: Optional[float] = None, duration_rel: Optional[float] = None,
                       streams: Optional[Sequence[str]] = None, streams_json: Optional[str] = None,
                       fif_path: Optional[Union[str, Path]] = None, mat_path: Optional[Union[str, Path]] = None,
                       cache_key_hex: Optional[str] = None, params_json: Optional[Union[str, Dict[str, Any]]] = None,
                       computed_at: Optional[datetime] = None, error: Optional[str] = None, preserve_advanced_status: bool = True) -> None:
        """Insert or update a session row. Only non-None fields overwrite existing values."""
        path = Path(xdf_path).resolve()
        filename = path.name
        if xdf_mtime is None and path.exists():
            try:
                xdf_mtime = float(path.stat().st_mtime)
            except OSError:
                xdf_mtime = None

        rec_dt = _ensure_aware(recording_datetime)
        if rec_dt is None and path.exists():
            rec_dt = self._try_parse_recording_datetime(path)

        day_iso = _day_date_iso(rec_dt)
        if first_timestamp_rel is None and rec_dt is not None:
            first_timestamp_rel = _rel_fraction_of_day(rec_dt)
        if duration_rel is None and duration_sec is not None:
            duration_rel = _duration_rel_from_sec(duration_sec)

        if isinstance(params_json, dict):
            params_json = json.dumps(params_json)

        resolved_streams_json: Optional[str] = streams_json
        if resolved_streams_json is None and streams is not None:
            resolved_streams_json = json.dumps([str(s) for s in streams if str(s)])

        source_root_str: Optional[str] = None
        if source_root is not None:
            sr_path = Path(source_root)
            source_root_str = str(sr_path.resolve()) if sr_path.exists() else str(sr_path)

        fif_str = str(Path(fif_path)) if fif_path is not None else None
        mat_str = str(Path(mat_path)) if mat_path is not None else None
        computed_iso = _datetime_to_iso(computed_at) if computed_at is not None else None
        rec_iso = _datetime_to_iso(rec_dt)
        updated_at = _utc_now_iso()

        with self._lock:
            with self._connect() as conn:
                existing = conn.execute("SELECT status FROM sessions WHERE xdf_path = ?", (str(path),)).fetchone()
                effective_status = status
                if existing is not None and preserve_advanced_status and status in (None, "discovered"):
                    prior = existing["status"]
                    if prior in ("computed", "exported", "failed", "computing", "partial"):
                        effective_status = prior
                if effective_status is None:
                    effective_status = existing["status"] if existing is not None else "discovered"
                if effective_status not in SESSION_STATUSES:
                    raise ValueError(f"Invalid status {effective_status!r}; expected one of {SESSION_STATUSES}")

                conn.execute(
                    """
                    INSERT INTO sessions (
                        xdf_path, xdf_filename, xdf_mtime, source_root, recording_datetime, recording_day_date,
                        duration_sec, first_timestamp_rel, duration_rel, status, streams_json,
                        fif_path, mat_path, cache_key_hex, params_json, computed_at, error, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(xdf_path) DO UPDATE SET
                        xdf_filename = excluded.xdf_filename,
                        xdf_mtime = COALESCE(excluded.xdf_mtime, sessions.xdf_mtime),
                        source_root = COALESCE(excluded.source_root, sessions.source_root),
                        recording_datetime = COALESCE(excluded.recording_datetime, sessions.recording_datetime),
                        recording_day_date = COALESCE(excluded.recording_day_date, sessions.recording_day_date),
                        duration_sec = COALESCE(excluded.duration_sec, sessions.duration_sec),
                        first_timestamp_rel = COALESCE(excluded.first_timestamp_rel, sessions.first_timestamp_rel),
                        duration_rel = COALESCE(excluded.duration_rel, sessions.duration_rel),
                        status = excluded.status,
                        streams_json = COALESCE(excluded.streams_json, sessions.streams_json),
                        fif_path = COALESCE(excluded.fif_path, sessions.fif_path),
                        mat_path = COALESCE(excluded.mat_path, sessions.mat_path),
                        cache_key_hex = COALESCE(excluded.cache_key_hex, sessions.cache_key_hex),
                        params_json = COALESCE(excluded.params_json, sessions.params_json),
                        computed_at = COALESCE(excluded.computed_at, sessions.computed_at),
                        error = CASE WHEN excluded.status = 'failed' THEN COALESCE(excluded.error, sessions.error)
                                     WHEN excluded.status IN ('computed', 'exported') THEN NULL
                                     ELSE COALESCE(excluded.error, sessions.error) END,
                        updated_at = excluded.updated_at
                    """,
                    (
                        str(path),
                        filename,
                        xdf_mtime,
                        source_root_str,
                        rec_iso,
                        day_iso,
                        duration_sec,
                        first_timestamp_rel,
                        duration_rel,
                        effective_status,
                        resolved_streams_json,
                        fif_str,
                        mat_str,
                        cache_key_hex,
                        params_json,
                        computed_iso if computed_iso is not None else (updated_at if effective_status in ("computed", "exported") else None),
                        error,
                        updated_at,
                    ),
                )
                conn.commit()


    @staticmethod
    def _try_parse_recording_datetime(path: Path) -> Optional[datetime]:
        try:
            dt = HistoricalData.extract_datetime_from_path(path)
            return _ensure_aware(dt)
        except ValueError:
            return None


    @staticmethod
    def display_filename_for_xdf_path(path: Union[str, Path], stored_filename: Optional[str] = None) -> str:
        """UI label for an XDF path: prefer ``session_*`` parent when basename is generic ``recording.xdf``."""
        p = Path(path)
        basename = (stored_filename or p.name or "session.xdf").strip() or "session.xdf"
        if basename.lower() == "recording.xdf" and p.parent.name.startswith("session_"):
            return p.parent.name
        return basename


    @staticmethod
    def _match_source_root(file_path: Path, candidate_roots: Sequence[Path]) -> Optional[Path]:
        file_norm = _norm_fs_str(file_path)
        best: Optional[Path] = None
        best_len = -1
        for root in candidate_roots:
            root_norm = _norm_fs_str(root)
            if file_norm == root_norm or file_norm.startswith(root_norm + os.sep):
                if len(root_norm) > best_len:
                    best = root
                    best_len = len(root_norm)
        ## END for root in candidate_roots...

        return best


    def discover_and_upsert(self, dirs: Union[Path, str, Sequence[Union[Path, str]]], recordings_extensions: Optional[List[str]] = None, n_most_recent: Optional[int] = None, *, enrich_streams: bool = False) -> int:
        """Scan directories for recording files and upsert as ``discovered`` (with optional stream chip inspection)."""
        if isinstance(dirs, (Path, str)):
            dir_list: List[Path] = [Path(dirs)]
        else:
            dir_list = [Path(p) for p in dirs]
        ext = recordings_extensions if recordings_extensions is not None else [".xdf"]
        found = list(HistoricalData.get_recording_files(recordings_dir=dir_list, recordings_extensions=ext, recursive=True))
        if n_most_recent is not None and n_most_recent > 0:
            found = found[:n_most_recent]

        for idx, a_path in enumerate(found):
            matched_root = self._match_source_root(Path(a_path), dir_list) or Path(a_path).parent
            self.upsert_session(xdf_path=a_path, status="discovered", source_root=matched_root, preserve_advanced_status=True)
            if (idx + 1) % 25 == 0:
                time.sleep(0)
        ## END for idx, a_path in enumerate(found)...

        if enrich_streams and found:
            self.enrich_streams_for_paths(found)
        return len(found)


    def enrich_streams_for_paths(self, paths: Sequence[Union[str, Path]]) -> int:
        """Inspect XDF stream headers for *paths* and persist ``streams_json`` chips."""
        enriched = 0
        for idx, raw_path in enumerate(paths):
            chips = inspect_xdf_stream_chips(raw_path)
            if chips:
                self.upsert_session(xdf_path=raw_path, streams=chips, preserve_advanced_status=True)
                enriched += 1
            if (idx + 1) % 8 == 0:
                time.sleep(0)
        ## END for idx, raw_path in enumerate(paths)...

        return enriched


    def mark_computing(self, xdf_path: Union[str, Path]) -> None:
        self.upsert_session(xdf_path=xdf_path, status="computing", preserve_advanced_status=False, error=None)


    def mark_computed(self, xdf_path: Union[str, Path], *, recording_datetime: Optional[datetime] = None, duration_sec: Optional[float] = None, streams: Optional[Sequence[str]] = None, cache_key_hex: Optional[str] = None, params_json: Optional[Union[str, Dict[str, Any]]] = None) -> None:
        self.upsert_session(
            xdf_path=xdf_path,
            status="computed",
            recording_datetime=recording_datetime,
            duration_sec=duration_sec,
            streams=streams,
            cache_key_hex=cache_key_hex,
            params_json=params_json,
            computed_at=datetime.now(tz=timezone.utc),
            preserve_advanced_status=False,
            error=None,
        )


    def mark_exported(self, xdf_path: Union[str, Path], *, fif_path: Optional[Union[str, Path]] = None, mat_path: Optional[Union[str, Path]] = None, recording_datetime: Optional[datetime] = None, duration_sec: Optional[float] = None, streams: Optional[Sequence[str]] = None) -> None:
        self.upsert_session(
            xdf_path=xdf_path,
            status="exported",
            fif_path=fif_path,
            mat_path=mat_path,
            recording_datetime=recording_datetime,
            duration_sec=duration_sec,
            streams=streams,
            computed_at=datetime.now(tz=timezone.utc),
            preserve_advanced_status=False,
            error=None,
        )


    def mark_failed(self, xdf_path: Union[str, Path], error: str) -> None:
        self.upsert_session(xdf_path=xdf_path, status="failed", error=str(error), preserve_advanced_status=False)


    def mark_partial(self, xdf_path: Union[str, Path], *, recording_datetime: Optional[datetime] = None, duration_sec: Optional[float] = None, streams: Optional[Sequence[str]] = None, params_json: Optional[Union[str, Dict[str, Any]]] = None) -> None:
        self.upsert_session(
            xdf_path=xdf_path,
            status="partial",
            recording_datetime=recording_datetime,
            duration_sec=duration_sec,
            streams=streams,
            params_json=params_json,
            computed_at=datetime.now(tz=timezone.utc),
            preserve_advanced_status=False,
            error=None,
        )


    def record_computation(self, xdf_path: Union[str, Path], *, node_id: str, cache_key_hex: str, params_json: Optional[Union[str, Dict[str, Any]]] = None, params_digest: Optional[str] = None, node_version: Optional[str] = None, protocol_version: Optional[str] = None, dep_keys_json: Optional[Union[str, Sequence[str]]] = None, computed_at: Optional[datetime] = None) -> None:
        """Upsert one provenance row for a completed computation node."""
        path_str = str(Path(xdf_path).resolve())
        if isinstance(params_json, dict):
            params_json = json.dumps(params_json, sort_keys=True, default=str)
        if isinstance(dep_keys_json, (list, tuple)):
            dep_keys_json = json.dumps(list(dep_keys_json))
        computed_iso = _datetime_to_iso(computed_at) if computed_at is not None else _utc_now_iso()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO session_computations (
                        xdf_path, node_id, cache_key_hex, params_json, params_digest,
                        node_version, protocol_version, dep_keys_json, computed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(xdf_path, node_id, cache_key_hex) DO UPDATE SET
                        params_json = excluded.params_json,
                        params_digest = excluded.params_digest,
                        node_version = excluded.node_version,
                        protocol_version = excluded.protocol_version,
                        dep_keys_json = excluded.dep_keys_json,
                        computed_at = excluded.computed_at
                    """,
                    (
                        path_str,
                        str(node_id),
                        str(cache_key_hex),
                        params_json,
                        params_digest,
                        node_version,
                        protocol_version,
                        dep_keys_json,
                        computed_iso,
                    ),
                )
                conn.commit()


    def record_computations_batch(self, xdf_path: Union[str, Path], node_metas: Mapping[str, Mapping[str, Any]], *, computed_at: Optional[datetime] = None) -> int:
        """Record many node provenance dicts (keys = node_id). Returns number of rows written."""
        n = 0
        for nid, meta in node_metas.items():
            if not isinstance(meta, Mapping):
                continue
            cache_key = meta.get("cache_key_hex")
            if not cache_key:
                continue
            self.record_computation(
                xdf_path,
                node_id=str(meta.get("node_id") or nid),
                cache_key_hex=str(cache_key),
                params_json=meta.get("params_json"),
                params_digest=meta.get("params_digest"),
                node_version=meta.get("node_version"),
                protocol_version=meta.get("protocol_version"),
                dep_keys_json=meta.get("dep_keys_json"),
                computed_at=computed_at,
            )
            n += 1
        ## END for nid, meta in node_metas.items()...

        return n


    def list_computations(self, xdf_path: Optional[Union[str, Path]] = None) -> pd.DataFrame:
        """Return provenance rows, optionally filtered to one session path."""
        with self._lock:
            with self._connect() as conn:
                if xdf_path is None:
                    df = pd.read_sql_query("SELECT * FROM session_computations ORDER BY xdf_path ASC, node_id ASC, computed_at ASC", conn)
                else:
                    path_str = str(Path(xdf_path).resolve())
                    df = pd.read_sql_query(
                        "SELECT * FROM session_computations WHERE xdf_path = ? ORDER BY node_id ASC, computed_at ASC",
                        conn,
                        params=(path_str,),
                    )
        return df


    def computation_coverage(self, xdf_path: Union[str, Path], expected_keys_by_node: Mapping[str, Mapping[str, Any]], *, required_goals: Optional[Sequence[str]] = None) -> Dict[str, Any]:
        """Compare catalog provenance to expected cache keys for the current recipe.

        *expected_keys_by_node* maps node_id -> meta with at least ``cache_key_hex`` (from
        ``expected_cache_keys_for_session``). *required_goals* defaults to all keys in that map
        that are treated as goals (callers typically pass ``effective_goals`` only).
        """
        goals = list(required_goals) if required_goals is not None else list(expected_keys_by_node.keys())
        df = self.list_computations(xdf_path)
        present: List[str] = []
        stale: List[str] = []
        missing: List[str] = []
        for nid in goals:
            expected = expected_keys_by_node.get(nid) or {}
            expected_key = str(expected.get("cache_key_hex") or "")
            rows = df[df["node_id"] == nid] if len(df) > 0 and "node_id" in df.columns else df.iloc[0:0]
            if len(rows) == 0:
                missing.append(nid)
                continue
            keys = set(str(k) for k in rows["cache_key_hex"].dropna().tolist())
            if expected_key and expected_key in keys:
                present.append(nid)
            else:
                stale.append(nid)
        ## END for nid in goals...

        n_req = len(goals)
        n_ok = len(present)
        return {
            "present": present,
            "stale": stale,
            "missing": missing,
            "n_required": n_req,
            "n_present": n_ok,
            "complete": n_req > 0 and n_ok == n_req and not stale and not missing,
            "coverage_label": f"{n_ok}/{n_req}" if n_req else "0/0",
        }


    def derive_status_from_coverage(self, coverage: Mapping[str, Any], *, has_export_artifact: bool = False, previous_status: Optional[str] = None) -> str:
        """Map coverage (+ export) to a catalog status string.

        ``computing`` is ephemeral mid-flight state and is intentionally *not* sticky here —
        callers that refresh after a finished run must be able to leave ``computing``.
        """
        if previous_status == "failed" and int(coverage.get("n_present") or 0) == 0:
            return "failed"
        if coverage.get("complete"):
            return "exported" if has_export_artifact else "computed"
        if int(coverage.get("n_present") or 0) > 0 or coverage.get("stale"):
            return "partial"
        if previous_status == "failed":
            return "failed"
        return "discovered"


    def refresh_status_from_recipe(self, xdf_path: Union[str, Path], expected_keys_by_node: Mapping[str, Mapping[str, Any]], *, required_goals: Optional[Sequence[str]] = None, params_json: Optional[Union[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
        """Recompute and persist derived status for one session; returns coverage dict (+ status)."""
        path = Path(xdf_path).resolve()
        coverage = self.computation_coverage(path, expected_keys_by_node, required_goals=required_goals)
        with self._lock:
            with self._connect() as conn:
                row = conn.execute("SELECT status, fif_path, mat_path FROM sessions WHERE xdf_path = ?", (str(path),)).fetchone()
        prev = row["status"] if row is not None else None
        has_export = bool(row and (row["fif_path"] or row["mat_path"])) if row is not None else False
        new_status = self.derive_status_from_coverage(coverage, has_export_artifact=has_export, previous_status=prev)
        self.upsert_session(
            xdf_path=path,
            status=new_status,
            params_json=params_json,
            preserve_advanced_status=False,
            error=None if new_status != "failed" else None,
        )
        coverage = dict(coverage)
        coverage["status"] = new_status
        return coverage


    def backfill_from_node_manifest(self, cache_root: Union[str, Path], *, xdf_paths: Optional[Sequence[Union[str, Path]]] = None) -> int:
        """Import provenance rows from DiskComputationCache ``node_manifest.csv``. Returns rows written."""
        from phopymnehelper.analysis.computations.cache import NODE_MANIFEST_COLUMNS

        manifest_path = Path(cache_root).joinpath("node_manifest.csv")
        if not manifest_path.is_file():
            # Also accept cache_root already pointing at node_cache.
            alt = Path(cache_root).parent.joinpath("node_cache", "node_manifest.csv") if Path(cache_root).name != "node_cache" else None
            if alt is not None and alt.is_file():
                manifest_path = alt
            else:
                return 0
        try:
            df = pd.read_csv(manifest_path)
        except Exception:
            return 0
        if len(df) == 0:
            return 0
        for col in NODE_MANIFEST_COLUMNS:
            if col not in df.columns:
                return 0
        ## END for col in NODE_MANIFEST_COLUMNS...

        allow: Optional[set] = None
        if xdf_paths is not None:
            allow = {str(Path(p).resolve()) for p in xdf_paths}
        n = 0
        for _, row in df.iterrows():
            sess = str(row.get("session_path") or "")
            if not sess:
                continue
            try:
                sess_resolved = str(Path(sess).resolve())
            except Exception:
                sess_resolved = sess
            if allow is not None and sess_resolved not in allow and sess not in allow:
                continue
            cache_key = str(row.get("cache_key_hex") or "")
            node_id = str(row.get("node_id") or "")
            if not cache_key or not node_id:
                continue
            self.record_computation(
                sess_resolved,
                node_id=node_id,
                cache_key_hex=cache_key,
                params_json=row.get("params_json"),
                node_version=str(row.get("node_version") or "") or None,
                protocol_version=str(row.get("protocol_version") or "") or None,
                dep_keys_json=row.get("dep_keys_json"),
                computed_at=_iso_to_datetime(str(row.get("computed_at") or "")) if row.get("computed_at") else None,
            )
            n += 1
        ## END for _, row in df.iterrows()...

        return n


    def sync_from_processed_batch(self, stream_infos_df: pd.DataFrame, active_only_out_eeg_raws: Sequence[Any], *, recordings_dir: Optional[Union[str, Path]] = None, status: str = "computed", summary_csv_path: Optional[Union[str, Path]] = None, extra_params: Optional[Dict[str, Any]] = None) -> int:
        """Upsert catalog rows from a finished ``process_XDFs_main`` batch, capturing stream chips when present."""
        if stream_infos_df is None or len(stream_infos_df) == 0:
            return 0

        recordings_dir_path = Path(recordings_dir) if recordings_dir is not None else None
        sidf = stream_infos_df
        if sidf.index.name == "xdf_dataset_idx" and "xdf_dataset_idx" in sidf.columns:
            sidf = sidf.drop(columns=["xdf_dataset_idx"])
        tmp_df = sidf.reset_index(drop=False)
        if "xdf_dataset_idx" in tmp_df.columns:
            dataset_ids = tmp_df["xdf_dataset_idx"].drop_duplicates().tolist()
        else:
            n_fallback = len(active_only_out_eeg_raws) if active_only_out_eeg_raws is not None else len(tmp_df)
            dataset_ids = list(range(n_fallback))

        n_updated = 0
        for dataset_idx in dataset_ids:
            rows = tmp_df[tmp_df["xdf_dataset_idx"] == dataset_idx] if "xdf_dataset_idx" in tmp_df.columns else tmp_df.iloc[[dataset_idx]]
            if len(rows) == 0:
                continue
            row = rows.iloc[0]
            xdf_path: Optional[Path] = None
            if "xdf_path" in rows.columns and pd.notna(row.get("xdf_path")):
                xdf_path = Path(str(row["xdf_path"]))
            elif "xdf_filename" in rows.columns and pd.notna(row.get("xdf_filename")):
                fname = str(row["xdf_filename"])
                if recordings_dir_path is not None:
                    xdf_path = recordings_dir_path.joinpath(fname)
                else:
                    xdf_path = Path(fname)
            if xdf_path is None:
                continue

            raw = None
            try:
                raw_idx = int(dataset_idx)
                if active_only_out_eeg_raws is not None and 0 <= raw_idx < len(active_only_out_eeg_raws):
                    raw = active_only_out_eeg_raws[raw_idx]
            except (TypeError, ValueError):
                raw = None

            meas_date = None
            duration_sec = None
            if raw is not None:
                meas_date = raw.info.get("meas_date", None)
                try:
                    duration_sec = float(raw.n_times) / float(raw.info["sfreq"]) if raw.info.get("sfreq") else None
                except Exception:
                    duration_sec = None
            else:
                if "recording_datetime" in rows.columns and pd.notna(row.get("recording_datetime")):
                    meas_date = row.get("recording_datetime")
                    if isinstance(meas_date, str):
                        try:
                            meas_date = datetime.fromisoformat(meas_date.replace("Z", "+00:00"))
                        except Exception:
                            meas_date = None
                if "eeg_duration_sec" in rows.columns and pd.notna(row.get("eeg_duration_sec")):
                    try:
                        duration_sec = float(row.get("eeg_duration_sec"))
                    except Exception:
                        duration_sec = None

            fif_path = None
            mat_path = None
            if "proccessed_fif_filename" in rows.columns and pd.notna(row.get("proccessed_fif_filename")):
                fif_path = str(row["proccessed_fif_filename"])
            if "proccessed_mat_filename" in rows.columns and pd.notna(row.get("proccessed_mat_filename")):
                mat_path = str(row["proccessed_mat_filename"])

            stream_names: List[str] = []
            for name_col in ("name", "stream_name"):
                if name_col in rows.columns:
                    stream_names.extend(str(v) for v in rows[name_col].dropna().tolist() if str(v))
            ## END for name_col in ("name", "stream_name")...

            stream_types: List[str] = []
            for type_col in ("type", "stream_type"):
                if type_col in rows.columns:
                    stream_types.extend(str(v) for v in rows[type_col].dropna().tolist() if str(v))
            ## END for type_col in ("type", "stream_type")...

            chips = stream_names_to_chips(stream_names, stream_types) if (stream_names or stream_types) else []

            params: Dict[str, Any] = dict(extra_params or {})
            if summary_csv_path is not None:
                params["summary_csv_path"] = str(Path(summary_csv_path))

            effective_status = "exported" if (fif_path or mat_path) and status == "computed" else status
            self.upsert_session(
                xdf_path=xdf_path,
                status=effective_status,
                source_root=recordings_dir_path,
                recording_datetime=meas_date if isinstance(meas_date, datetime) else None,
                duration_sec=duration_sec,
                streams=chips if chips else None,
                fif_path=fif_path,
                mat_path=mat_path,
                params_json=params if params else None,
                computed_at=datetime.now(tz=timezone.utc),
                preserve_advanced_status=False,
                error=None,
            )
            n_updated += 1
        ## END for dataset_idx in dataset_ids...

        return n_updated


    def load_sessions_dataframe(self) -> pd.DataFrame:
        with self._lock:
            with self._connect() as conn:
                df = pd.read_sql_query("SELECT * FROM sessions ORDER BY recording_datetime ASC, xdf_filename ASC", conn)
        if len(df) == 0:
            return df
        df["recording_datetime"] = df["recording_datetime"].map(_iso_to_datetime)
        df["recording_day_date"] = df["recording_day_date"].map(_iso_to_datetime)
        if "streams_json" in df.columns:
            df["streams"] = df["streams_json"].map(_parse_streams_json)
        else:
            df["streams"] = [[] for _ in range(len(df))]
        return df


    def refresh_routine_labels(self) -> int:
        """Resolve ``routine_id`` / ``routine_name`` from PhoPyBehavioralHelper bindings for each session day.

        Returns the number of session rows updated.
        """
        from phopybehavioralhelper.bootstrap import ensure_loaded
        from phopybehavioralhelper.routines.resolve import active_routine

        catalog = ensure_loaded()
        df = self.load_sessions_dataframe()
        if len(df) == 0:
            return 0
        pending: List[tuple] = []
        for idx, row in enumerate(df.itertuples()):
            day_dt = getattr(row, "recording_day_date", None)
            if day_dt is None or pd.isna(day_dt):
                continue
            if isinstance(day_dt, pd.Timestamp):
                day = day_dt.date()
            elif isinstance(day_dt, datetime):
                day = day_dt.date()
            else:
                continue
            if not isinstance(day, date) or pd.isna(day):
                continue
            routine = active_routine(catalog, day)
            rid = routine.id if routine is not None else None
            rname = routine.name if routine is not None else None
            cur_rid = getattr(row, "routine_id", None)
            cur_name = getattr(row, "routine_name", None)
            if cur_rid is not None and not isinstance(cur_rid, str) and pd.isna(cur_rid):
                cur_rid = None
            if cur_name is not None and not isinstance(cur_name, str) and pd.isna(cur_name):
                cur_name = None
            if cur_rid == rid and cur_name == rname:
                continue
            pending.append((rid, rname, _utc_now_iso(), str(row.xdf_path)))
            if (idx + 1) % 40 == 0:
                time.sleep(0)
        ## END for idx, row in enumerate(df.itertuples())...

        if not pending:
            return 0
        with self._lock:
            with self._connect() as conn:
                conn.executemany(
                    "UPDATE sessions SET routine_id = ?, routine_name = ?, updated_at = ? WHERE xdf_path = ?",
                    pending,
                )
                conn.commit()
        return len(pending)


    def list_sessions_in_local_window(self, *, start_local=None, end_local=None, weekdays=None, timezone_name: str = "America/Los_Angeles", xdf_paths=None):
        """Return XDF paths in a local-date / weekday window (delegates to cross_session.selection)."""
        from phoofflineeeganalysis.analysis.cross_session.selection import list_sessions_in_local_window as _list

        return _list(self, start_local=start_local, end_local=end_local, weekdays=weekdays, timezone_name=timezone_name, xdf_paths=xdf_paths)


    def load_calendar_dataframe(self) -> pd.DataFrame:
        """Return a DataFrame shaped for ``CalendarDatasource`` / the month-grid calendar."""
        df = self.load_sessions_dataframe()
        if len(df) == 0:
            return pd.DataFrame(
                columns=[
                    "xdf_path",
                    "xdf_filename",
                    "name",
                    "source_root",
                    "recording_datetime",
                    "recording_day_date",
                    "duration_sec",
                    "first_timestamp_rel",
                    "duration_rel",
                    "status",
                    "streams",
                    "fif_path",
                    "mat_path",
                    "error",
                    "routine_id",
                    "routine_name",
                ]
            )

        out = df.copy()
        out["name"] = "Epoc X"
        for idx, row in out.iterrows():
            if pd.isna(row.get("first_timestamp_rel")) and row.get("recording_datetime") is not None:
                out.at[idx, "first_timestamp_rel"] = _rel_fraction_of_day(row["recording_datetime"])
            if pd.isna(row.get("duration_rel")):
                if pd.notna(row.get("duration_sec")):
                    out.at[idx, "duration_rel"] = _duration_rel_from_sec(float(row["duration_sec"]))
                else:
                    out.at[idx, "duration_rel"] = 0.05
            if pd.isna(row.get("first_timestamp_rel")):
                out.at[idx, "first_timestamp_rel"] = 0.1
        ## END for idx, row in out.iterrows()...

        return out


    def source_summary_by_root(self, candidate_roots: Optional[Sequence[Path]] = None) -> Dict[str, Dict[str, Any]]:
        """Summarize session counts and latest update time grouped by LabRecorder root."""
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute("SELECT xdf_path, source_root, updated_at FROM sessions").fetchall()

        roots = list(candidate_roots) if candidate_roots is not None else []
        summary: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            raw_sr = row["source_root"]
            matched_key: Optional[str] = None
            if raw_sr:
                matched_key = _norm_fs_str(raw_sr)
            elif row["xdf_path"]:
                m = self._match_source_root(Path(row["xdf_path"]), roots) if roots else None
                matched_key = _norm_fs_str(m if m is not None else Path(row["xdf_path"]).parent)
            if not matched_key:
                continue
            last_up = row["updated_at"]
            prev = summary.get(matched_key)
            if prev is None:
                summary[matched_key] = {"count": 1, "last_scanned_at": last_up}
            else:
                prev["count"] = int(prev["count"]) + 1
                if last_up and (prev["last_scanned_at"] is None or str(last_up) > str(prev["last_scanned_at"])):
                    prev["last_scanned_at"] = last_up
        ## END for row in rows...

        return summary


def get_or_create_catalog(db_path: Optional[Union[str, Path]] = None, pickled_data_path: Optional[Path] = None) -> SessionCatalog:
    path = Path(db_path) if db_path is not None else default_catalog_path(pickled_data_path=pickled_data_path)
    return SessionCatalog(path)


__all__ = [
    "SESSION_STATUSES",
    "SessionCatalog",
    "default_catalog_path",
    "get_or_create_catalog",
    "inspect_xdf_stream_chips",
]
