"""Synthetic JSONL coverage for interaction parse, detectors, day stitch, store, and catalog ingest."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from phoofflineeeganalysis.interaction_events.aggregate import stitch_focus_intervals
from phoofflineeeganalysis.interaction_events.detectors import get_detector, registered_detector_ids
from phoofflineeeganalysis.interaction_events.intervals import make_intervals_df
from phoofflineeeganalysis.interaction_events.parse import catalog_span_datetimes, filename_start_datetime, load_jsonl
from phoofflineeeganalysis.interaction_events.pipeline import InteractionEventsPipeline
from phoofflineeeganalysis.interaction_events.store import InteractionStore
from phoofflineeeganalysis.offline_data_manager.media_catalog import MediaCatalog, SourceSpec
from phoofflineeeganalysis.offline_data_manager.media_modalities import stream_names_to_chips


def _event(event_type: str, t: float, **extra) -> dict:
    row = {"event_type": event_type, "summary": extra.pop("summary", event_type), "wall_clock_unix": t, "lsl_local_clock": t}
    row.update(extra)
    return row


def _write_jsonl(path: Path, rows: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")


def _sample_events() -> pd.DataFrame:
    t0 = 1_700_000_000.0
    rows = [
        _event("session_start", t0, summary="SESSION_START"),
        _event("focus_changed", t0 + 1, summary="Focus Cursor", process_name="Cursor.exe", window_title="main.py"),
        _event("focus_changed", t0 + 20, summary="Focus Chrome", process_name="chrome.exe", window_title="Inbox"),
        _event("window_opened", t0 + 21, summary="Opened", window_title="Inbox", process_name="chrome.exe"),
        _event("control_invoked", t0 + 22, summary="Clicked Send", control_name="Send", control_type="Button"),
        _event("menu_opened", t0 + 23, summary="File menu", window_title="Inbox"),
        _event("file_path", t0 + 24, summary="Opened path", path="C:/work/notes.txt"),
        _event("window_minimized", t0 + 25, summary="Minimized", window_title="Inbox"),
        _event("focus_changed", t0 + 30, summary="Focus Cursor", process_name="Cursor.exe", window_title="main.py"),
    ]
    # Rapid switches inside one minute.
    for i in range(10):
        rows.append(_event("focus_changed", t0 + 40 + i, summary=f"switch {i}", process_name=f"app{i}.exe", window_title=f"w{i}"))
    ## END for i in range(10)...

    rows.append(_event("session_stop", t0 + 80, summary="SESSION_STOP"))
    return pd.DataFrame(rows)


def test_filename_and_span(tmp_path: Path) -> None:
    path = tmp_path / "interaction_2026-12-11_08-08-37_seg001.jsonl"
    _write_jsonl(path, [_event("focus_changed", 1_700_000_000.0, summary="a"), _event("focus_changed", 1_700_000_010.0, summary="b")])
    start = filename_start_datetime(path)
    assert start is not None
    assert start.year == 2026 and start.month == 12 and start.day == 11
    assert start.hour == 8 and start.minute == 8
    span_start, span_end, duration = catalog_span_datetimes(path)
    assert span_start is not None and span_end is not None
    assert duration == 10.0


def test_detectors_and_registry() -> None:
    assert {"app_focus", "window_lifecycle", "ui_actions", "switch_rate"} <= set(registered_detector_ids())
    events = _sample_events()
    focus = get_detector("app_focus").detect(events, {}, {})
    assert len(focus.intervals) >= 3
    assert (focus.intervals["label"].astype(str).str.contains("Cursor.exe")).any()
    life = get_detector("window_lifecycle").detect(events, {}, {})
    assert set(life.intervals["label"].astype(str).str.split(":").str[0]) >= {"window_opened", "window_minimized"}
    actions = get_detector("ui_actions").detect(events, {}, {})
    assert len(actions.intervals) == 3
    rate = get_detector("switch_rate").detect(events, {"switches_per_min": 8.0, "bin_s": 60.0}, {})
    assert (rate.timeseries["series"] == "focus_switches_per_min").any()
    assert (rate.intervals["label"] == "rapid_switching").any()


def test_stitch_same_label_across_segments() -> None:
    intervals = make_intervals_df(
        [
            {"start_unix": 10.0, "end_unix": 20.0, "label": "Cursor.exe | main.py", "video_path": "a.jsonl"},
            {"start_unix": 21.0, "end_unix": 30.0, "label": "Cursor.exe | main.py", "video_path": "b.jsonl"},
            {"start_unix": 40.0, "end_unix": 50.0, "label": "chrome.exe | Inbox", "video_path": "b.jsonl"},
        ],
        "app_focus",
    )
    merged = stitch_focus_intervals(intervals, max_gap_s=2.0)
    focus = merged.loc[merged["detector_id"] == "app_focus"]
    assert len(focus) == 2
    cursor = focus.loc[focus["label"] == "Cursor.exe | main.py"].iloc[0]
    assert float(cursor["start_unix"]) == 10.0
    assert float(cursor["end_unix"]) == 30.0


def test_pipeline_store_roundtrip_two_segments(tmp_path: Path) -> None:
    t0 = 1_700_000_000.0
    seg1 = tmp_path / "interaction_2023-11-14_08-13-20_seg001.jsonl"
    seg2 = tmp_path / "interaction_2023-11-14_08-13-20_seg002.jsonl"
    _write_jsonl(seg1, [
        _event("focus_changed", t0, summary="Cursor", process_name="Cursor.exe", window_title="main.py"),
        _event("focus_changed", t0 + 10, summary="Chrome", process_name="chrome.exe", window_title="Inbox"),
    ])
    _write_jsonl(seg2, [
        _event("focus_changed", t0 + 11, summary="Cursor", process_name="Cursor.exe", window_title="main.py"),
        _event("session_stop", t0 + 40, summary="SESSION_STOP"),
    ])
    store = InteractionStore(tmp_path / "out")
    pipe = InteractionEventsPipeline(recipe={"output_root": str(store.root), "timezone": "UTC", "max_gap_s": 2.0}, store=store)
    results = pipe.run_paths([seg1, seg2], force=True)
    assert len(results) == 1
    day, result = next(iter(results.items()))
    assert result.status == "computed"
    assert result.n_logs == 2
    loaded_iv, loaded_ts, loaded_events, manifest = store.load_day(day)
    assert len(loaded_iv) == len(result.intervals)
    assert len(loaded_events) == 4
    assert "app_focus" in set(loaded_iv["detector_id"].astype(str))
    assert manifest["n_logs"] == 2
    assert len(loaded_ts) >= 0


def test_catalog_discovers_jsonl(tmp_path: Path) -> None:
    root = tmp_path / "interaction_logs"
    path = root / "interaction_2026-12-11_08-08-37.jsonl"
    _write_jsonl(path, [_event("focus_changed", 1_700_000_000.0, summary="a"), _event("session_stop", 1_700_000_030.0, summary="SESSION_STOP")])
    (root / "notes.txt").write_text("ignore", encoding="utf-8")
    catalog = MediaCatalog(tmp_path / "media.sqlite")
    counts = catalog.discover_and_upsert([SourceSpec(category="InteractionEvents", path=root, recursive=False)], min_age_s=0.0, skip_incomplete=True)
    assert counts["upserted_events"] == 1
    df = catalog.load_videos_df()
    assert len(df) == 1
    assert df.iloc[0]["media_kind"] == "events"
    assert df.iloc[0]["category"] == "InteractionEvents"
    assert float(df.iloc[0]["duration_sec"]) == 30.0
    assert stream_names_to_chips(["InteractionEvents"], ["Events"])[0] == "Interaction"
