"""Synthetic coverage for ddagrab catalog filtering, day parquet conversion, store, and status tables."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd

from phoofflineeeganalysis.offline_data_manager.media_catalog import MediaCatalog
from phoofflineeeganalysis.offline_data_manager.screen_recording_analysis import is_ddagrab_desktop_filename, screen_videos_df_from_catalog
from phoofflineeeganalysis.screen_recording.convert import convert_graph_results, events_to_display_intervals
from phoofflineeeganalysis.screen_recording.pipeline import SCREEN_DETECTOR_IDS, ScreenRecordingPipeline
from phoofflineeeganalysis.screen_recording.store import ScreenStore
from phoofflineeeganalysis.screen_recording_cli import _days_from_args, main as cli_main


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"mkv")
    return path


def test_ddagrab_filename_filter() -> None:
    assert is_ddagrab_desktop_filename("2026-12-21_09-00-00_mon0.mkv")
    assert is_ddagrab_desktop_filename(r"C:\rec\2026-12-21_09-00-00_mon1.mkv")
    assert not is_ddagrab_desktop_filename("screen.mp4")
    assert not is_ddagrab_desktop_filename("CAM_2026-12-21T090000.mkv")
    assert not is_ddagrab_desktop_filename("2026-12-21_09-00-00.mkv")


def test_catalog_keeps_only_ddagrab_desktop(tmp_path: Path) -> None:
    catalog = MediaCatalog(tmp_path / "media.sqlite")
    desktop = _touch(tmp_path / "desktop" / "2026-12-21_09-00-00_mon0.mkv")
    sharex = _touch(tmp_path / "screen" / "ShareX_2026-12-21.mp4")
    catalog.upsert_video(video_path=desktop, category="ScreenRecordings", source_root=desktop.parent, start_datetime=datetime(2026, 12, 21, 9, 0, 0), duration_sec=3600.0)
    catalog.upsert_video(video_path=sharex, category="ScreenRecordings", source_root=sharex.parent, start_datetime=datetime(2026, 12, 21, 10, 0, 0), duration_sec=30.0)
    df = screen_videos_df_from_catalog(catalog)
    assert len(df) == 1
    assert Path(str(df.iloc[0]["video_file_path"])).name == desktop.name
    assert int(df.iloc[0]["monitor"]) == 0
    day_df = screen_videos_df_from_catalog(catalog, days=["2026-12-21"])
    assert len(day_df) == 1
    other = screen_videos_df_from_catalog(catalog, days=["2026-12-20"])
    assert other.empty


def test_convert_and_store_roundtrip(tmp_path: Path) -> None:
    idle = pd.DataFrame([{"t_start": 100.0, "t_end": 180.0, "t_duration": 80.0, "label": "idle", "score": 80.0, "video_file_path": "a.mkv"}])
    events = pd.DataFrame([{"t": 120.0, "label": "window_switch", "score": 22.0, "video_file_path": "a.mkv", "extra": {"match_hamming": 1}}])
    frustration = pd.DataFrame([{"t_start": 200.0, "t_end": 230.0, "t_duration": 30.0, "label": "possible_frustration", "score": 2.1, "video_file_path": None}])
    bins = pd.DataFrame([{"t": 110.0, "activity_level": 0.4, "active_sec_frac": 0.5, "scene_changes_per_min": 1.0, "toggles_per_min": 0.0}])
    tables = convert_graph_results({"screen_idle": {"intervals_df": idle}, "screen_scene_changes": {"events_df": events}, "screen_frustration_score": {"intervals_df": frustration}, "screen_activity_rate": {"bins_df": bins}}, monitor=0)
    assert set(tables["intervals"]["detector_id"].astype(str)) >= {"screen_idle", "screen_scene_changes", "screen_frustration_score"}
    assert float(tables["intervals"].loc[tables["intervals"]["label"] == "idle", "start_unix"].iloc[0]) == 100.0
    ticks = events_to_display_intervals(tables["events"])
    assert float(ticks.iloc[0]["duration_s"]) == 1.0
    assert "screen_activity_rate.activity_level" not in tables["timeseries"].columns
    assert (tables["timeseries"]["series"] == "activity_level").any()

    store = ScreenStore(tmp_path / "out")
    store.write_day("2026-12-21", tables["intervals"], tables["timeseries"], tables["events"], {"n_videos": 1})
    loaded_iv, loaded_ts, loaded_ev, manifest = store.load_day("2026-12-21")
    assert len(loaded_iv) == len(tables["intervals"])
    assert len(loaded_ev) == 1
    assert manifest["n_videos"] == 1
    assert store.has_day("2026-12-21")


def test_status_tables_and_cached_day(tmp_path: Path) -> None:
    catalog = MediaCatalog(tmp_path / "media.sqlite")
    desktop = _touch(tmp_path / "desktop" / "2026-12-21_09-00-00_mon0.mkv")
    catalog.upsert_video(video_path=desktop, category="ScreenRecordings", source_root=desktop.parent, start_datetime=datetime(2026, 12, 21, 9, 0, 0), duration_sec=60.0)
    catalog.upsert_screen_result(video_path=desktop, status="computed", n_events=3)
    catalog.upsert_screen_day(day="2026-12-21", status="computed", n_videos=1, n_intervals=2, day_dir=tmp_path / "out" / "days" / "2026-12-21")
    results = catalog.load_screen_results_df([desktop])
    assert len(results) == 1
    assert results.iloc[0]["status"] == "computed"
    days = catalog.load_screen_days_df()
    assert days.iloc[0]["day"] == "2026-12-21"

    store = ScreenStore(tmp_path / "out")
    empty_iv = pd.DataFrame(columns=["start_unix", "end_unix", "start_utc", "end_utc", "duration_s", "label", "detector_id", "confidence", "video_path", "meta_json"])
    store.write_day("2026-12-21", empty_iv, pd.DataFrame(columns=["t_unix", "detector_id", "series", "value"]), pd.DataFrame(columns=["t_unix", "label", "detector_id", "score", "video_path", "extra_json"]), {"n_videos": 1})
    pipe = ScreenRecordingPipeline(recipe={"output_root": str(store.root)}, store=store, catalog=catalog)
    out = pipe.run_days(["2026-12-21"], force=False)
    assert out["2026-12-21"].status == "cached"


def test_cli_days_and_list(capsys) -> None:
    class Args:
        day = ["2026-12-21"]
        since = "2026-12-20"
        until = "2026-12-21"

    days = _days_from_args(Args())
    assert days == ["2026-12-20", "2026-12-21"]
    assert cli_main(["--list-detectors"]) == 0
    printed = capsys.readouterr().out
    for did in SCREEN_DETECTOR_IDS:
        assert did in printed
