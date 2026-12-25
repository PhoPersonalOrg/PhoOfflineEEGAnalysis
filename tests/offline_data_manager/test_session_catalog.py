"""Unit tests for SessionCatalog streams_json, source_root, and sync_from_processed_batch chips."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from phoofflineeeganalysis.offline_data_manager.media_modalities import stream_names_to_chips
from phoofflineeeganalysis.offline_data_manager.session_catalog import SessionCatalog


def test_stream_names_to_chips_mapping() -> None:
    chips = stream_names_to_chips(["Epoc X", "Epoc X Motion", "Epoc X eQuality", "TextLogger"])
    assert chips == ["EEG", "Motion", "CQ", "Markers"]


def test_session_catalog_streams_roundtrip_and_batch_sync(tmp_path: Path) -> None:
    db_path = tmp_path / "sessions.sqlite"
    sc = SessionCatalog(db_path)
    lab_dir = tmp_path / "sub-P001"
    lab_dir.mkdir()
    xdf_a = lab_dir / "ses_a.xdf"

    sc.upsert_session(
        xdf_path=xdf_a,
        status="discovered",
        source_root=lab_dir,
        recording_datetime=datetime(2026, 11, 12, 14, 0, 0, tzinfo=timezone.utc),
        duration_sec=1200.0,
        streams=["EEG", "Motion", "CQ"],
    )

    cal_df = sc.load_calendar_dataframe()
    assert len(cal_df) == 1
    assert cal_df.iloc[0]["streams"] == ["EEG", "Motion", "CQ"]

    batch_df = pd.DataFrame(
        [
            {"xdf_dataset_idx": 0, "xdf_filename": "ses_a.xdf", "name": "Epoc X", "recording_datetime": "2026-11-12T14:00:00+00:00", "eeg_duration_sec": 1205.0, "proccessed_fif_filename": str(tmp_path / "ses_a_raw.fif")},
            {"xdf_dataset_idx": 0, "xdf_filename": "ses_a.xdf", "name": "Epoc X Motion"},
            {"xdf_dataset_idx": 0, "xdf_filename": "ses_a.xdf", "name": "Epoc X eQuality"},
            {"xdf_dataset_idx": 0, "xdf_filename": "ses_a.xdf", "name": "EventBoard"},
        ]
    )
    n_synced = sc.sync_from_processed_batch(batch_df, [], recordings_dir=lab_dir, status="computed")
    assert n_synced == 1

    updated_df = sc.load_calendar_dataframe()
    row = updated_df.iloc[0]
    assert row["status"] == "exported"
    assert row["streams"] == ["EEG", "Motion", "CQ", "Markers"]
    assert str(row["fif_path"]).endswith("ses_a_raw.fif")

    src_summary = sc.source_summary_by_root(candidate_roots=[lab_dir])
    assert len(src_summary) == 1
    only_entry = next(iter(src_summary.values()))
    assert only_entry["count"] == 1


def test_refresh_status_from_recipe_leaves_computing_after_complete(tmp_path: Path) -> None:
    """After mark_computing, a successful recipe refresh must leave computing (not stick)."""
    db_path = tmp_path / "sessions.sqlite"
    sc = SessionCatalog(db_path)
    xdf = tmp_path / "ses_b.xdf"
    xdf.write_bytes(b"XDF:")
    sc.upsert_session(xdf_path=xdf, status="discovered")
    sc.mark_computing(xdf)

    expected = {
        "spectogram": {"cache_key_hex": "abc123", "node_id": "spectogram"},
        "eeg_bandpower": {"cache_key_hex": "def456", "node_id": "eeg_bandpower"},
    }
    sc.record_computations_batch(
        xdf,
        {
            "spectogram": {"node_id": "spectogram", "cache_key_hex": "abc123"},
            "eeg_bandpower": {"node_id": "eeg_bandpower", "cache_key_hex": "def456"},
        },
    )
    coverage = sc.refresh_status_from_recipe(xdf, expected, required_goals=["spectogram", "eeg_bandpower"])
    assert coverage["complete"] is True
    assert coverage["status"] == "computed"
    assert sc.load_sessions_dataframe().iloc[0]["status"] == "computed"


def test_refresh_status_from_recipe_partial_when_incomplete(tmp_path: Path) -> None:
    db_path = tmp_path / "sessions.sqlite"
    sc = SessionCatalog(db_path)
    xdf = tmp_path / "ses_c.xdf"
    xdf.write_bytes(b"XDF:")
    sc.mark_computing(xdf)
    expected = {
        "spectogram": {"cache_key_hex": "abc123", "node_id": "spectogram"},
        "eeg_bandpower": {"cache_key_hex": "def456", "node_id": "eeg_bandpower"},
    }
    sc.record_computation(xdf, node_id="spectogram", cache_key_hex="abc123")
    coverage = sc.refresh_status_from_recipe(xdf, expected, required_goals=["spectogram", "eeg_bandpower"])
    assert coverage["status"] == "partial"
    assert sc.load_sessions_dataframe().iloc[0]["status"] == "partial"


def test_discover_nested_flutter_session_recording_xdf(tmp_path: Path) -> None:
    """Recursive discover finds session_*/recording.xdf and parses datetime from the parent folder."""
    root = tmp_path / "EmotivSessions"
    session_dir = root / "session_2026-12-08T15-32-15.936809"
    session_dir.mkdir(parents=True)
    recording = session_dir / "recording.xdf"
    recording.write_bytes(b"XDF:")

    db_path = tmp_path / "sessions.sqlite"
    sc = SessionCatalog(db_path)
    n = sc.discover_and_upsert(root)
    assert n == 1

    df = sc.load_sessions_dataframe()
    assert len(df) == 1
    row = df.iloc[0]
    assert Path(row["xdf_path"]).resolve() == recording.resolve()
    assert row["xdf_filename"] == "recording.xdf"
    assert Path(row["source_root"]).resolve() == root.resolve()
    rec_dt = row["recording_datetime"]
    assert isinstance(rec_dt, datetime)
    assert rec_dt.replace(tzinfo=None) == datetime(2026, 12, 8, 15, 32, 15)


def test_discover_flat_labrecorder_xdf_still_works(tmp_path: Path) -> None:
    lab_dir = tmp_path / "sub-P001"
    lab_dir.mkdir()
    xdf = lab_dir / "LabRecorder_Apogee_2025-11-04T105347.435Z_eeg.xdf"
    xdf.write_bytes(b"XDF:")

    sc = SessionCatalog(tmp_path / "sessions.sqlite")
    n = sc.discover_and_upsert(lab_dir)
    assert n == 1
    row = sc.load_sessions_dataframe().iloc[0]
    assert row["xdf_filename"] == xdf.name
    rec_dt = row["recording_datetime"]
    assert isinstance(rec_dt, datetime)
    assert rec_dt.replace(tzinfo=None) == datetime(2025, 11, 4, 10, 53, 47)


def test_display_filename_for_flutter_recording_xdf() -> None:
    nested = Path("/data/EmotivSessions/session_2026-12-08T15-32-15.936809/recording.xdf")
    assert SessionCatalog.display_filename_for_xdf_path(nested) == "session_2026-12-08T15-32-15.936809"
    assert SessionCatalog.display_filename_for_xdf_path(nested, stored_filename="recording.xdf") == "session_2026-12-08T15-32-15.936809"

    flat = Path("/data/sub-P001/LabRecorder_2025-11-04T105347.xdf")
    assert SessionCatalog.display_filename_for_xdf_path(flat) == "LabRecorder_2025-11-04T105347.xdf"
    assert SessionCatalog.display_filename_for_xdf_path(flat, stored_filename="LabRecorder_2025-11-04T105347.xdf") == "LabRecorder_2025-11-04T105347.xdf"
