"""Tests for multi-session & full-day XDF timeline handoff from PhoOfflineEEGAnalysis."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QItemSelectionModel, Qt, QThread
from PyQt5.QtNetwork import QLocalServer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QAbstractItemView, QApplication

from phoofflineeeganalysis.analysis import timeline_handoff
from phoofflineeeganalysis.offline_data_manager.ui.main_window import PhoOfflineDataManagerWindow
from phoofflineeeganalysis.offline_data_manager.ui.sample_data import SAMPLE_ANCHOR_DAY, build_populated_sample_service


def test_day_detail_multi_select_and_open_all_day(tmp_path: Path, monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    svc = build_populated_sample_service(tmp_path)
    win = PhoOfflineDataManagerWindow(service=svc, auto_select_latest_day=False)
    win.show()
    win.calendar_panel.set_selected_day(SAMPLE_ANCHOR_DAY)
    win._on_day_selected(SAMPLE_ANCHOR_DAY)
    app.processEvents()

    panel = win.day_detail_panel
    assert panel.records_list.selectionMode() == QAbstractItemView.ExtendedSelection

    # With 0 rows selected on a day with 2 EEG sessions, Timeline + Compute All day are enabled
    panel.records_list.clearSelection()
    panel.records_list.setCurrentItem(None)
    app.processEvents()
    assert panel.btn_open_timeline.isEnabled()
    assert "2" in panel.btn_open_timeline.text()
    assert panel.btn_open_day_timeline.isEnabled()
    assert panel.btn_compute.isEnabled()
    assert panel.btn_compute.text() == "Compute All (2)"

    captured_calls: list[tuple[list[str], str]] = []

    def _fake_open_sessions(records_or_paths, *, mode: str = "append", **_kw) -> str:
        names = [r.get("filename") if isinstance(r, dict) else Path(str(r)).name for r in records_or_paths]
        captured_calls.append((names, mode))
        return "ipc"

    monkeypatch.setattr(svc, "open_sessions_in_timeline", _fake_open_sessions)

    def _wait_handoff(expected: int) -> None:
        deadline = time.time() + 5.0
        while time.time() < deadline:
            app.processEvents()
            if len(captured_calls) >= expected and win._timeline_handoff_thread is None:
                return
            time.sleep(0.01)
        raise AssertionError(f"timeline handoff did not finish: calls={len(captured_calls)} expected={expected} thread={win._timeline_handoff_thread}")

    computed_batches: list[list[str]] = []

    def _fake_start_compute(records):
        computed_batches.append([r["filename"] for r in records])

    monkeypatch.setattr(win, "_start_compute_sessions", _fake_start_compute)

    # 1) Clicking primary Open button with nothing selected opens ALL 2 EEG sessions of the day
    QTest.mouseClick(panel.btn_open_timeline, Qt.LeftButton, Qt.NoModifier)
    _wait_handoff(1)
    assert len(captured_calls) == 1
    assert len(captured_calls[0][0]) == 2
    assert captured_calls[0][1] == "append"

    # 1b) Compute with nothing selected targets all day EEG sessions
    QTest.mouseClick(panel.btn_compute, Qt.LeftButton, Qt.NoModifier)
    app.processEvents()
    assert len(computed_batches) == 1
    assert len(computed_batches[0]) == 2

    # 2) Multi-select both EEG session rows in records_list -> 'Open 2 in Timeline'
    eeg_rows = []
    for row_idx in range(panel.records_list.count()):
        it = panel.records_list.item(row_idx)
        rec = it.data(Qt.UserRole)
        if isinstance(rec, dict) and rec.get("kind") == "session":
            eeg_rows.append(row_idx)
    ## END for row_idx in range(panel.records_list.count())...

    assert len(eeg_rows) == 2
    panel.records_list.clearSelection()
    for row_idx in eeg_rows:
        panel.records_list.item(row_idx).setSelected(True)
    ## END for row_idx in eeg_rows...

    panel.records_list.setCurrentRow(eeg_rows[0], QItemSelectionModel.NoUpdate)
    app.processEvents()
    assert len(panel.selected_eeg_records()) == 2
    assert panel.btn_open_timeline.text() == "Open 2 in Timeline"

    # Shift+Click triggers 'replace' mode on multi-selection
    QTest.mouseClick(panel.btn_open_timeline, Qt.LeftButton, Qt.ShiftModifier)
    _wait_handoff(2)
    assert len(captured_calls) == 2
    assert len(captured_calls[1][0]) == 2
    assert captured_calls[1][1] == "replace"

    # 2b) Alt+Click stamps prefer_cached_bundles=False (skip pyramid stores)
    captured_kw: list[dict] = []

    def _fake_open_sessions_kw(records_or_paths, *, mode: str = "append", **_kw) -> str:
        names = [r.get("filename") if isinstance(r, dict) else Path(str(r)).name for r in records_or_paths]
        flags = [r.get("prefer_cached_bundles") if isinstance(r, dict) else None for r in records_or_paths]
        captured_calls.append((names, mode))
        captured_kw.append({"prefer_cached_bundles": flags})
        return "ipc"

    monkeypatch.setattr(svc, "open_sessions_in_timeline", _fake_open_sessions_kw)
    QTest.mouseClick(panel.btn_open_timeline, Qt.LeftButton, Qt.AltModifier)
    _wait_handoff(3)
    assert len(captured_calls) == 3
    assert captured_calls[2][1] == "append"
    assert captured_kw[-1]["prefer_cached_bundles"]
    assert all(flag is False for flag in captured_kw[-1]["prefer_cached_bundles"])

    # 3) Context menu on multi-selection offers multi-selected Open & Replace actions
    ctx_menu = panel.build_context_menu_for_record(panel.selected_eeg_records()[0])
    texts = [a.text() for a in ctx_menu.actions() if not a.isSeparator()]
    assert "Open 2 Selected in Timeline" in texts
    assert "Replace Timeline with 2 Selected" in texts

    rep_action = next(a for a in ctx_menu.actions() if a.text() == "Replace Timeline with 2 Selected")
    rep_action.trigger()
    _wait_handoff(4)
    assert len(captured_calls) == 4
    assert captured_calls[3][1] == "replace"

    win.close()
    app.processEvents()


def test_day_detail_multi_select_compute(tmp_path: Path, monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    svc = build_populated_sample_service(tmp_path)
    win = PhoOfflineDataManagerWindow(service=svc, auto_select_latest_day=False)
    win.show()
    win.calendar_panel.set_selected_day(SAMPLE_ANCHOR_DAY)
    win._on_day_selected(SAMPLE_ANCHOR_DAY)
    app.processEvents()

    panel = win.day_detail_panel
    eeg_rows = []
    for row_idx in range(panel.records_list.count()):
        it = panel.records_list.item(row_idx)
        rec = it.data(Qt.UserRole)
        if isinstance(rec, dict) and rec.get("kind") == "session":
            eeg_rows.append(row_idx)
            xdf_path = Path(str(rec.get("xdf_path") or rec.get("path")))
            xdf_path.parent.mkdir(parents=True, exist_ok=True)
            if not xdf_path.is_file():
                xdf_path.write_bytes(b"XDF:")
    ## END for row_idx in range(panel.records_list.count())...

    assert len(eeg_rows) == 2
    panel.records_list.clearSelection()
    for row_idx in eeg_rows:
        panel.records_list.item(row_idx).setSelected(True)
    ## END for row_idx in eeg_rows...

    panel.records_list.setCurrentRow(eeg_rows[-1], QItemSelectionModel.NoUpdate)
    app.processEvents()
    assert len(panel.selected_eeg_records()) == 2
    assert panel.btn_compute.isEnabled()
    assert panel.btn_compute.text() == "Compute 2"

    computed_batches: list[list[str]] = []

    def _fake_start_compute(records):
        computed_batches.append([r["filename"] for r in records])

    monkeypatch.setattr(win, "_start_compute_sessions", _fake_start_compute)
    QTest.mouseClick(panel.btn_compute, Qt.LeftButton, Qt.NoModifier)
    app.processEvents()
    assert len(computed_batches) == 1
    assert len(computed_batches[0]) == 2

    ctx_menu = panel.build_context_menu_for_record(panel.selected_eeg_records()[0])
    texts = [a.text() for a in ctx_menu.actions() if not a.isSeparator()]
    assert any(t.startswith("Compute 2") for t in texts)

    win.close()
    app.processEvents()


def test_compute_queue_while_job_running(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    svc = build_populated_sample_service(tmp_path)
    win = PhoOfflineDataManagerWindow(service=svc, auto_select_latest_day=False)
    win.show()
    win.calendar_panel.set_selected_day(SAMPLE_ANCHOR_DAY)
    win._on_day_selected(SAMPLE_ANCHOR_DAY)
    app.processEvents()

    panel = win.day_detail_panel
    eeg_recs = []
    for row_idx in range(panel.records_list.count()):
        it = panel.records_list.item(row_idx)
        rec = it.data(Qt.UserRole)
        if isinstance(rec, dict) and rec.get("kind") == "session":
            xdf_path = Path(str(rec.get("xdf_path") or rec.get("path")))
            xdf_path.parent.mkdir(parents=True, exist_ok=True)
            if not xdf_path.is_file():
                xdf_path.write_bytes(b"XDF:")
            eeg_recs.append(rec)
    ## END for row_idx in range(panel.records_list.count())...

    assert len(eeg_recs) == 2

    # Simulate an active compute job that allows enqueue
    win._active_thread = object()  # type: ignore[assignment]
    win._allow_compute_enqueue = True
    win._active_compute_keys = {win._compute_record_key(eeg_recs[0])}
    win._job_name = "Compute 1 sessions"
    panel.set_job_running(True, allow_compute_enqueue=True)
    app.processEvents()

    assert panel.btn_compute.isEnabled()
    assert panel.btn_compute.text().startswith("Queue")

    win._start_compute_sessions([eeg_recs[1]])
    assert len(win._compute_queue) == 1
    assert win._compute_record_key(win._compute_queue[0]) == win._compute_record_key(eeg_recs[1])

    # Duplicate enqueue is ignored
    win._start_compute_sessions([eeg_recs[1]])
    assert len(win._compute_queue) == 1

    # Active session is not re-queued
    win._start_compute_sessions([eeg_recs[0]])
    assert len(win._compute_queue) == 1

    win._active_thread = None
    win._allow_compute_enqueue = False
    win._last_job_cancelled = False
    started: list[list[str]] = []
    original_start = win._start_compute_sessions

    def _drain_start(records):
        started.append([r["filename"] for r in records])

    win._start_compute_sessions = _drain_start  # type: ignore[method-assign]
    win._drain_compute_queue()
    assert len(started) == 1
    assert started[0] == [eeg_recs[1]["filename"]]
    win._start_compute_sessions = original_start  # type: ignore[method-assign]

    win.close()
    app.processEvents()


def test_open_sessions_in_timeline_batch_ipc_and_clean_spawn_env(tmp_path: Path, monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    xdf_a = tmp_path / "sess_a.xdf"
    xdf_b = tmp_path / "sess_b.xdf"
    xdf_a.write_bytes(b"XDF:")
    xdf_b.write_bytes(b"XDF:")

    # 1) Verify batch IPC payload over real QLocalServer
    server_name = f"pho_handoff_test_{os.getpid()}_{int(time.time() * 1000)}"
    QLocalServer.removeServer(server_name)
    server = QLocalServer()
    received_payloads: list[dict] = []

    def _on_conn() -> None:
        while server.hasPendingConnections():
            sock = server.nextPendingConnection()
            if sock is None:
                continue
            if sock.bytesAvailable() > 0 or sock.waitForReadyRead(200):
                raw = bytes(sock.readAll()).decode("utf-8").strip()
                if raw:
                    received_payloads.append(json.loads(raw.splitlines()[0]))
            sock.write(b'{"ok":true,"accepted":true}\n')
            sock.flush()
            sock.waitForBytesWritten(200)
        ## END while server.hasPendingConnections()...

    server.newConnection.connect(_on_conn)
    assert server.listen(server_name)
    try:
        records = [
            {"xdf_path": str(xdf_a), "recording_datetime": datetime(2026, 3, 15, 10, 0, tzinfo=timezone.utc), "duration_sec": None, "status": "discovered"},
            {"xdf_path": str(xdf_b), "recording_datetime": datetime(2026, 3, 15, 12, 0, tzinfo=timezone.utc), "duration_sec": 600.0, "status": "computed"},
        ]
        res = timeline_handoff.open_sessions_in_timeline(records, mode="replace", server_name=server_name, connect_attempts=1)
        app.processEvents()
        assert res == "ipc"
        assert len(received_payloads) == 1
        msg = received_payloads[0]
        assert msg["cmd"] == "show_sessions"
        assert msg["mode"] == "replace"
        assert len(msg["sessions"]) == 2
        # Discovered session with duration_sec=None must keep end=None (no fake +3600s)
        assert msg["sessions"][0]["end"] is None
        assert msg["sessions"][0]["prefer_cached_spectrograms"] is True
        assert msg["sessions"][0]["prefer_cached_bundles"] is True
        assert msg["sessions"][1]["end"] is not None
        assert msg["sessions"][1]["prefer_cached_spectrograms"] is True
        assert msg["sessions"][1]["prefer_cached_bundles"] is True
    finally:
        server.close()
        QLocalServer.removeServer(server_name)

    # 2) Verify cold-start spawn passes multiple --show-session args in one Popen and strips PyQt5 env vars
    fake_timeline_root = tmp_path / "fake_pyPhoTimeline"
    fake_timeline_root.mkdir()
    (fake_timeline_root / "main_offline_timeline.py").write_text("# stub\n", encoding="utf-8")

    popen_calls: list[dict] = []

    def _fake_popen(cmd, cwd=None, env=None, **kwargs):
        popen_calls.append({"cmd": list(cmd), "cwd": str(cwd), "env": dict(env or {}), **kwargs})
        return MagicMock()

    monkeypatch.setenv("PYPHOTIMELINE_ROOT", str(fake_timeline_root))
    monkeypatch.setenv("QT_API", "pyqt5")
    monkeypatch.setenv("VIRTUAL_ENV", str(tmp_path / "parent_venv"))
    monkeypatch.setattr(timeline_handoff, "_LAST_SPAWN_MONOTONIC", 0.0)
    monkeypatch.setattr("subprocess.Popen", _fake_popen)

    dead_server = f"pho_dead_server_{os.getpid()}_{int(time.time() * 1000)}"
    res_spawn = timeline_handoff.open_sessions_in_timeline(
        [{"xdf_path": str(xdf_a), "status": "discovered"}, {"xdf_path": str(xdf_b), "status": "exported"}],
        mode="append",
        server_name=dead_server,
        connect_attempts=1,
    )
    assert res_spawn == "spawned"
    assert len(popen_calls) == 1
    cmd_args = popen_calls[0]["cmd"]
    child_env = popen_calls[0]["env"]
    assert cmd_args.count("--show-session") == 2
    assert str(xdf_a.resolve()) in cmd_args
    assert str(xdf_b.resolve()) in cmd_args
    assert "--prefer-cached-spectrograms" in cmd_args
    assert "--no-cached-bundles" not in cmd_args
    assert "QT_API" not in child_env
    assert child_env.get("PYTHONUNBUFFERED") == "1"
    assert popen_calls[0]["stdin"] is subprocess.DEVNULL
    assert popen_calls[0]["stderr"] is subprocess.STDOUT
    assert popen_calls[0]["stdout"] is not None
    if sys.platform == "win32":
        flags = int(popen_calls[0]["creationflags"])
        assert flags & subprocess.CREATE_NEW_PROCESS_GROUP
        assert flags & subprocess.CREATE_NO_WINDOW
        assert not (flags & subprocess.DETACHED_PROCESS)
        assert flags & subprocess.CREATE_BREAKAWAY_FROM_JOB
        assert popen_calls[0].get("startupinfo") is None
    else:
        assert popen_calls[0]["start_new_session"] is True

    # 3) Alt-style handoff (prefer_cached_bundles=False) cold-starts with --no-cached-bundles
    popen_calls.clear()
    monkeypatch.setattr(timeline_handoff, "_LAST_SPAWN_MONOTONIC", 0.0)
    res_spawn_no_bundles = timeline_handoff.open_sessions_in_timeline(
        [{"xdf_path": str(xdf_a), "status": "computed", "prefer_cached_bundles": False}],
        mode="replace",
        server_name=dead_server,
        connect_attempts=1,
    )
    assert res_spawn_no_bundles == "spawned"
    assert len(popen_calls) == 1
    assert "--no-cached-bundles" in popen_calls[0]["cmd"]
    assert "VIRTUAL_ENV" not in popen_calls[0]["env"]
    assert popen_calls[0]["stdin"] is subprocess.DEVNULL


def test_socket_wait_pumps_events_only_on_gui_thread() -> None:
    app = QApplication.instance() or QApplication([])
    assert timeline_handoff._caller_is_gui_thread() is True

    class _Probe(QThread):
        def run(self) -> None:
            self.saw_gui = timeline_handoff._caller_is_gui_thread()

    probe = _Probe()
    probe.start()
    assert probe.wait(3000)
    assert probe.saw_gui is False
    app.processEvents()


def test_spawn_retries_without_breakaway_when_access_denied(tmp_path: Path, monkeypatch) -> None:
    if sys.platform != "win32":
        return
    xdf_a = tmp_path / "sess_a.xdf"
    xdf_a.write_bytes(b"XDF:")
    fake_timeline_root = tmp_path / "fake_pyPhoTimeline"
    fake_timeline_root.mkdir()
    (fake_timeline_root / "main_offline_timeline.py").write_text("# stub\n", encoding="utf-8")
    flags_seen: list[int] = []

    def _fake_popen(cmd, cwd=None, env=None, **kwargs):
        flags_seen.append(int(kwargs.get("creationflags") or 0))
        if len(flags_seen) == 1:
            err = OSError("access denied")
            err.winerror = 5
            raise err
        return MagicMock()

    monkeypatch.setenv("PYPHOTIMELINE_ROOT", str(fake_timeline_root))
    monkeypatch.setattr(timeline_handoff, "_LAST_SPAWN_MONOTONIC", 0.0)
    monkeypatch.setattr("subprocess.Popen", _fake_popen)
    dead_server = f"pho_breakaway_{os.getpid()}_{int(time.time() * 1000)}"
    res = timeline_handoff.open_sessions_in_timeline([{"xdf_path": str(xdf_a)}], mode="append", server_name=dead_server, connect_attempts=1)
    assert res == "spawned"
    assert len(flags_seen) == 2
    assert flags_seen[0] & subprocess.CREATE_BREAKAWAY_FROM_JOB
    assert not (flags_seen[1] & subprocess.CREATE_BREAKAWAY_FROM_JOB)
    assert flags_seen[1] & subprocess.CREATE_NO_WINDOW
    assert not (flags_seen[1] & subprocess.DETACHED_PROCESS)
    assert flags_seen[1] & subprocess.CREATE_NEW_PROCESS_GROUP


def test_handoff_profile_log_gated_by_env(tmp_path: Path, monkeypatch) -> None:
    xdf_a = tmp_path / "sess_a.xdf"
    xdf_b = tmp_path / "sess_b.xdf"
    xdf_a.write_bytes(b"XDF:")
    xdf_b.write_bytes(b"XDF:")
    monkeypatch.setattr(timeline_handoff.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(timeline_handoff, "_LAST_SPAWN_MONOTONIC", 0.0)
    monkeypatch.setattr(timeline_handoff, "try_send_show_sessions", lambda *a, **kw: (True, True))

    log_path = tmp_path / "pypho_timeline_profile" / "podm_handoff.log"
    monkeypatch.delenv("PHO_TIMELINE_PROFILE", raising=False)
    assert timeline_handoff.open_sessions_in_timeline([xdf_a, xdf_b], mode="append", connect_attempts=1) == "ipc"
    assert not log_path.exists()

    monkeypatch.setenv("PHO_TIMELINE_PROFILE", "1")
    assert timeline_handoff.open_sessions_in_timeline([xdf_a, xdf_b], mode="replace", connect_attempts=1) == "ipc"
    assert log_path.exists()
    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert "count=2" in lines[0]
    assert "mode=replace" in lines[0]
    assert "elapsed_ms=" in lines[0]
    assert "result=ipc" in lines[0]
