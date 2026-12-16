"""Binge day pipeline persists epochs and a calendar index."""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from phoofflineeeganalysis.binge_epochs.iograph_load import load_iograph_detail_for_day, merge_iograph_detail_frames, resolve_iograph_csv_dirs, resolve_iograph_sqlite_path
from phoofflineeeganalysis.binge_epochs.pipeline import compute_binge_day
from phoofflineeeganalysis.binge_epochs.store import BingeDayIndex, BingeEpochStore

TZ = ZoneInfo("America/Los_Angeles")


def _unix(hour: int, minute: int) -> float:
    return datetime(2026, 10, 8, hour, minute, tzinfo=TZ).timestamp()


def _moving(t0: float, t1: float) -> pd.DataFrame:
    t = np.arange(t0, t1, 1.0, dtype=float)
    return pd.DataFrame({"t": t, "x": np.arange(len(t), dtype=float) * 2.0, "y": np.zeros(len(t))})


def test_mouse_sleep_bout_round_trip(tmp_path):
    detail = _moving(_unix(0, 40), _unix(1, 20))
    first = compute_binge_day("2026-10-08", [], force=True, output_root=tmp_path, detail_df=detail, interaction_intervals_df=pd.DataFrame())
    assert first.status == "computed"
    assert first.n_intervals >= 1
    epochs = BingeEpochStore(tmp_path).load_intervals("2026-10-08")
    assert list(epochs.columns) == ["start_t", "stop_t", "label", "comment"]
    assert (epochs["label"] == "binge").all()
    assert (epochs["comment"] == "").all()
    index = BingeDayIndex(tmp_path).load_calendar_dataframe()
    assert int(index.iloc[0]["n_intervals"]) == first.n_intervals
    second = compute_binge_day("2026-10-08", [], output_root=tmp_path, detail_df=detail, interaction_intervals_df=pd.DataFrame())
    assert second.skipped is True


def _write_mouse_db(path, t_unix: np.ndarray, x: np.ndarray, y: np.ndarray) -> None:
    t_us = np.rint(np.asarray(t_unix, dtype=float) * 1_000_000.0).astype(np.int64)
    conn = sqlite3.connect(path)
    try:
        conn.executescript(
            """
            CREATE TABLE sessions (
              session_id INTEGER PRIMARY KEY,
              started_at_us INTEGER NOT NULL,
              ended_at_us INTEGER,
              app_version TEXT,
              host TEXT
            );
            CREATE TABLE samples (
              session_id INTEGER NOT NULL,
              t_wall_us INTEGER NOT NULL,
              t_mono_us INTEGER NOT NULL,
              x INTEGER,
              y INTEGER
            );
            """
        )
        conn.execute("INSERT INTO sessions (session_id, started_at_us, ended_at_us) VALUES (1, ?, ?)", (int(t_us[0]), int(t_us[-1])))
        rows = [(1, int(t_us[i]), int(t_us[i] - t_us[0]), int(x[i]), int(y[i])) for i in range(len(t_us))]
        conn.executemany("INSERT INTO samples (session_id, t_wall_us, t_mono_us, x, y) VALUES (?, ?, ?, ?, ?)", rows)
    finally:
        conn.commit()
        conn.close()


def test_sqlite_day_without_xdf_round_trip(tmp_path):
    t = np.arange(_unix(0, 40), _unix(1, 20), 1.0)
    outside = np.array([_unix(0, 0) - 3600.0])
    db = tmp_path / "iograph_mouse.sqlite"
    _write_mouse_db(db, np.concatenate([outside, t]), np.concatenate([[0.0], np.arange(len(t), dtype=float) * 2.0]), np.zeros(len(t) + 1))
    loaded = load_iograph_detail_for_day("2026-10-08", [], sqlite_path=db)
    assert len(loaded) == len(t)
    assert float(loaded["t"].min()) >= _unix(0, 0)
    output = tmp_path / "out"
    absent_csv = tmp_path / "no-csv-dir"
    first = compute_binge_day("2026-10-08", [], force=True, output_root=output, sqlite_path=db, csv_dir=absent_csv, interaction_intervals_df=pd.DataFrame())
    assert first.status == "computed"
    assert first.n_intervals >= 1
    second = compute_binge_day("2026-10-08", [], output_root=output, sqlite_path=db, csv_dir=absent_csv, interaction_intervals_df=pd.DataFrame())
    assert second.skipped is True
    os.utime(db, (db.stat().st_atime, db.stat().st_mtime + 5))
    third = compute_binge_day("2026-10-08", [], output_root=output, sqlite_path=db, csv_dir=absent_csv, interaction_intervals_df=pd.DataFrame())
    assert third.skipped is False


def _write_iograph_csv(path, times_ms, xs, ys) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"time": times_ms, "x": xs, "y": ys}).to_csv(path, index=False)


def test_csv_folder_without_xdf_round_trip(tmp_path):
    folder = tmp_path / "csv"
    times_ms = list(range(0, 40 * 60 * 1000, 1000))
    _write_iograph_csv(
        folder / "IOGraphica - 2026-10-08_00-40-00_0.6700h.csv",
        times_ms + [24 * 60 * 60 * 1000],
        [float(i) * 2.0 for i in range(len(times_ms))] + [0.0],
        [0.0] * (len(times_ms) + 1),
    )
    loaded = load_iograph_detail_for_day("2026-10-08", [], csv_dir=folder)
    assert len(loaded) == len(times_ms)
    assert float(loaded["t"].min()) >= _unix(0, 0)
    output = tmp_path / "out"
    first = compute_binge_day("2026-10-08", [], force=True, output_root=output, sqlite_path=tmp_path / "missing.sqlite", csv_dir=folder, interaction_intervals_df=pd.DataFrame())
    assert first.status == "computed"
    assert first.n_intervals >= 1
    second = compute_binge_day("2026-10-08", [], output_root=output, sqlite_path=tmp_path / "missing.sqlite", csv_dir=folder, interaction_intervals_df=pd.DataFrame())
    assert second.skipped is True


def test_csv_sample_within_5ms_of_sqlite_is_dropped(tmp_path):
    folder = tmp_path / "csv"
    _write_iograph_csv(folder / "IOGraphica - 2026-10-08_00-40-00_0.0100h.csv", [0, 10_000], [99.0, 8.0], [0.0, 0.0])
    t0 = _unix(0, 40)
    db = tmp_path / "iograph_mouse.sqlite"
    _write_mouse_db(db, np.array([t0]), np.array([7.0]), np.array([0.0]))
    loaded = load_iograph_detail_for_day("2026-10-08", [], sqlite_path=db, csv_dir=folder)
    xs = set(loaded["x"].tolist())
    assert 7.0 in xs or 7 in xs
    assert 99.0 not in xs and 99 not in xs
    assert 8.0 in xs or 8 in xs


def test_resolve_csv_explicit_missing_does_not_fall_through(tmp_path, monkeypatch):
    monkeypatch.setenv("PHO_IOGRAPH_CSV_DIR", str(tmp_path))
    assert resolve_iograph_csv_dirs(tmp_path / "missing") == []
    assert resolve_iograph_csv_dirs(None) == [tmp_path]


def test_xdf_samples_within_5ms_of_sqlite_are_dropped():
    sqlite_df = pd.DataFrame({"t": [1000.0, 1001.0], "x": [0.0, 1.0], "y": [0.0, 0.0]})
    xdf_df = pd.DataFrame({"t": [1000.002, 1010.0], "x": [9.0, 8.0], "y": [0.0, 0.0]})
    merged = merge_iograph_detail_frames(sqlite_df, xdf_df)
    assert len(merged) == 3
    assert 9.0 not in set(merged["x"].tolist())
    assert 8.0 in set(merged["x"].tolist())


def test_resolve_explicit_missing_does_not_fall_through(tmp_path, monkeypatch):
    real = tmp_path / "iograph_mouse.sqlite"
    real.write_text("", encoding="utf-8")
    monkeypatch.setenv("PHO_IOGRAPH_SQLITE", str(real))
    assert resolve_iograph_sqlite_path(tmp_path / "missing.sqlite") is None
    assert resolve_iograph_sqlite_path(None) == real


def test_interaction_focus_during_sleep_round_trip(tmp_path):
    focus = pd.DataFrame({
        "start_unix": [_unix(0, 40)],
        "end_unix": [_unix(1, 25)],
        "detector_id": ["app_focus"],
        "label": ["editor"],
    })
    result = compute_binge_day("2026-10-08", [], force=True, output_root=tmp_path, detail_df=pd.DataFrame(columns=["t", "x", "y"]), interaction_intervals_df=focus)
    assert result.n_intervals >= 1
    epochs = BingeEpochStore(tmp_path).load_intervals("2026-10-08")
    assert epochs.iloc[0]["label"] == "binge"
    assert epochs.iloc[0]["comment"] == ""
