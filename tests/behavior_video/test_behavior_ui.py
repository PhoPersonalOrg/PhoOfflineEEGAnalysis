"""Day Detail behavior actions: status chip, Behavior button, and context menu emit ``computeBehaviorRequested``."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

QtWidgets = pytest.importorskip("PyQt5.QtWidgets")


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _records():
    base = {"kind": "video", "category": "WebcamRecordings", "media_kind": "video", "start": None, "end": None, "streams": []}
    return [
        {**base, "filename": "CAM_a.mkv", "path": "C:/tmp/CAM_a.mkv", "video_path": "C:/tmp/CAM_a.mkv", "behavior_status": "computed"},
        {**base, "filename": "CAM_b.mkv", "path": "C:/tmp/CAM_b.mkv", "video_path": "C:/tmp/CAM_b.mkv"},
        {**base, "filename": "screen.mp4", "path": "C:/tmp/screen.mp4", "video_path": "C:/tmp/screen.mp4", "category": "ScreenRecordings"},
    ]


def test_behavior_button_and_menu(app):
    from datetime import datetime, timezone

    from phoofflineeeganalysis.offline_data_manager.ui.widgets.day_detail import DayDetailPanel, is_behavior_video_record

    recs = _records()
    assert [is_behavior_video_record(r) for r in recs] == [True, True, False]
    panel = DayDetailPanel()
    panel.set_day_records(days=[datetime(2026, 12, 7, tzinfo=timezone.utc)], records=recs)
    got = []
    panel.computeBehaviorRequested.connect(lambda r, force: got.append(([x["filename"] for x in r], force)))

    assert panel.btn_compute_behavior.isEnabled() and panel.btn_compute_behavior.text() == "Behavior (2)"
    panel.btn_compute_behavior.click()
    assert got[-1] == (["CAM_a.mkv", "CAM_b.mkv"], False)

    rec_a = next(panel.records_list.item(i).data(256) for i in range(panel.records_list.count()) if panel.records_list.item(i).data(256).get("filename") == "CAM_a.mkv")
    texts = [a.text() for a in panel.build_context_menu_for_record(rec_a).actions() if a.text()]
    assert "Run Behavior Analysis" in texts and "Re-run Behavior Analysis (force)" in texts
    assert "Run Behavior Analysis for All Day Webcam Videos (2)" in texts
    force_act = next(a for a in panel.build_context_menu_for_record(rec_a).actions() if a.text() == "Re-run Behavior Analysis (force)")
    force_act.trigger()
    assert got[-1] == (["CAM_a.mkv"], True)

    rec_screen = next(r for r in recs if r["category"] == "ScreenRecordings")
    screen_texts = [a.text() for a in panel.build_context_menu_for_record(rec_screen).actions() if a.text()]
    assert "Run Behavior Analysis" not in screen_texts
