"""Day Detail screen actions: status chip, Screen button, and context menu emit ``computeScreenRequested``."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

QtWidgets = pytest.importorskip("PyQt5.QtWidgets")


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _records():
    base = {"kind": "video", "category": "ScreenRecordings", "media_kind": "video", "start": None, "end": None, "streams": []}
    return [
        {**base, "filename": "2026-12-21_09-00-00_mon0.mkv", "path": "C:/tmp/2026-12-21_09-00-00_mon0.mkv", "video_path": "C:/tmp/2026-12-21_09-00-00_mon0.mkv", "screen_status": "computed"},
        {**base, "filename": "2026-12-21_10-00-00_mon0.mkv", "path": "C:/tmp/2026-12-21_10-00-00_mon0.mkv", "video_path": "C:/tmp/2026-12-21_10-00-00_mon0.mkv"},
        {**base, "filename": "ShareX_clip.mp4", "path": "C:/tmp/ShareX_clip.mp4", "video_path": "C:/tmp/ShareX_clip.mp4"},
        {"kind": "video", "category": "WebcamRecordings", "filename": "CAM_a.mkv", "path": "C:/tmp/CAM_a.mkv", "video_path": "C:/tmp/CAM_a.mkv", "streams": []},
    ]


def test_screen_button_and_menu(app):
    from datetime import datetime, timezone

    from phoofflineeeganalysis.offline_data_manager.ui.widgets.day_detail import DayDetailPanel, is_screen_desktop_record

    recs = _records()
    assert [is_screen_desktop_record(r) for r in recs] == [True, True, False, False]
    panel = DayDetailPanel()
    panel.set_day_records(days=[datetime(2026, 12, 21, tzinfo=timezone.utc)], records=recs)
    got = []
    panel.computeScreenRequested.connect(lambda r, force: got.append(([x["filename"] for x in r], force)))

    assert panel.btn_compute_screen.isEnabled() and panel.btn_compute_screen.text() == "Screen (2)"
    panel.btn_compute_screen.click()
    assert got[-1] == (["2026-12-21_09-00-00_mon0.mkv", "2026-12-21_10-00-00_mon0.mkv"], False)

    rec_a = next(panel.records_list.item(i).data(256) for i in range(panel.records_list.count()) if panel.records_list.item(i).data(256).get("filename") == "2026-12-21_09-00-00_mon0.mkv")
    texts = [a.text() for a in panel.build_context_menu_for_record(rec_a).actions() if a.text()]
    assert "Run Screen Analysis" in texts and "Re-run Screen Analysis (force)" in texts
    rec_sharex = next(r for r in recs if r["filename"] == "ShareX_clip.mp4")
    sharex_texts = [a.text() for a in panel.build_context_menu_for_record(rec_sharex).actions() if a.text()]
    assert "Run Screen Analysis" not in sharex_texts
