"""Tests for Batch Analysis Lab API, artifacts, snapshot, and Qt smoke."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication

from phoofflineeeganalysis.batch_lab.artifact_store import BatchArtifactStore
from phoofflineeeganalysis.batch_lab.context import BatchLabContext
from phoofflineeeganalysis.batch_lab.jupyter_handoff import write_startup_script
from phoofflineeeganalysis.batch_lab.ui.batch_lab_window import BatchLabWindow
from phoofflineeeganalysis.batch_lab.viewers.registry import get_viewer_class, registered_node_ids
from phoofflineeeganalysis.offline_data_manager.ui.sample_data import SAMPLE_ANCHOR_DAY, build_populated_sample_service


def test_artifact_store_roundtrip(tmp_path: Path) -> None:
    store = BatchArtifactStore(root=tmp_path / "arts")
    result = {
        "times": np.linspace(0, 10, 20),
        "embedding": np.random.randn(20, 3),
        "component_names": ["PC1", "PC2", "PC3"],
        "config_dict": {"n_components": 3, "method": "pca"},
        "n_windows": 20,
    }
    p = store.save("eeg_manifold", "abc123deadbeef01", result, xdf_path=tmp_path / "ses.xdf")
    assert p.is_file()
    loaded = store.load("eeg_manifold", "abc123deadbeef01")
    assert loaded is not None
    assert loaded["n_windows"] == 20
    assert loaded["component_names"] == ["PC1", "PC2", "PC3"]
    assert loaded["embedding"].shape == (20, 3)


def test_batch_lab_context_snapshot_and_selection(tmp_path: Path) -> None:
    svc = build_populated_sample_service(tmp_path)
    day_recs = [r for r in svc.day_records(SAMPLE_ANCHOR_DAY) if r.get("kind") == "session"]
    assert len(day_recs) >= 1
    lab = BatchLabContext.from_service(svc, selection=day_recs[:2] if len(day_recs) > 1 else day_recs)
    assert len(lab.selection) >= 1
    assert lab.goals
    cov = lab.coverage(node_id="eeg_manifold")
    assert "n_selection" in cov

    snap = tmp_path / "snap.json"
    lab.write_snapshot(snap)
    lab2 = BatchLabContext.from_snapshot(snap)
    assert len(lab2.selection) == len(lab.selection)
    assert lab2.active_node_id == lab.active_node_id

    startup = tmp_path / "startup.py"
    write_startup_script(snap, startup)
    assert "BatchLabContext.from_snapshot" in startup.read_text(encoding="utf-8")


def test_viewer_registry_has_eeg_manifold() -> None:
    assert "eeg_manifold" in registered_node_ids()
    assert get_viewer_class("eeg_manifold") is not None
    assert "cognitive_spectral" in registered_node_ids()
    assert get_viewer_class("cognitive_spectral") is not None


def test_day_detail_batch_lab_button(tmp_path: Path, monkeypatch) -> None:
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest

    from phoofflineeeganalysis.offline_data_manager.ui.main_window import PhoOfflineDataManagerWindow

    app = QApplication.instance() or QApplication([])
    svc = build_populated_sample_service(tmp_path)
    win = PhoOfflineDataManagerWindow(service=svc, auto_select_latest_day=False)
    win.show()
    win.calendar_panel.set_selected_day(SAMPLE_ANCHOR_DAY)
    win._on_day_selected(SAMPLE_ANCHOR_DAY)
    app.processEvents()

    panel = win.day_detail_panel
    panel.records_list.clearSelection()
    app.processEvents()
    assert panel.btn_open_batch_lab.isEnabled()

    captured: list[list] = []

    def _fake_open(_service, records, *, parent=None):
        captured.append(list(records))
        return object()

    monkeypatch.setattr(
        "phoofflineeeganalysis.batch_lab.ui.batch_lab_window.open_batch_lab",
        _fake_open,
    )
    QTest.mouseClick(panel.btn_open_batch_lab, Qt.LeftButton, Qt.NoModifier)
    app.processEvents()
    assert len(captured) == 1
    assert len(captured[0]) >= 1

    win.close()
    app.processEvents()


def test_coverage_distinguishes_provenance_only_vs_loadable(tmp_path: Path, monkeypatch) -> None:
    svc = build_populated_sample_service(tmp_path)
    day_recs = [r for r in svc.day_records(SAMPLE_ANCHOR_DAY) if r.get("kind") == "session"]
    lab = BatchLabContext.from_service(svc, selection=day_recs[:1])
    lab.artifact_store = BatchArtifactStore(root=tmp_path / "arts")
    xdf = Path(str(day_recs[0]["xdf_path"]))
    xdf.parent.mkdir(parents=True, exist_ok=True)
    if not xdf.is_file():
        xdf.write_bytes(b"XDF:")
    key = "a" * 16
    svc.session_catalog.record_computation(xdf, node_id="eeg_manifold", cache_key_hex=key, params_json="{}")

    # Make expected-key coverage treat this as present by stubbing expected_keys
    monkeypatch.setattr(
        lab,
        "expected_keys",
        lambda path, goals=None: {"eeg_manifold": {"cache_key_hex": key, "node_id": "eeg_manifold"}},
    )

    cov = lab.coverage(node_id="eeg_manifold")
    assert xdf.name in (cov.get("unloadable_sessions") or [])
    assert xdf.name not in (cov.get("loadable_sessions") or [])
    assert cov.get("n_loadable") == 0

    captured: dict = {}

    def _fake_compute(paths, *, progress=None, **kw):
        captured["paths"] = list(paths)
        captured["kw"] = dict(kw)
        return {"ok": True}

    monkeypatch.setattr(lab.service, "compute_sessions", _fake_compute)
    out = lab.ensure_computed("eeg_manifold")
    assert out["skipped"] is False
    assert out["n"] == 1
    assert captured["kw"].get("force_computation_goals") == ["eeg_manifold"]

    # After saving an artifact, session becomes loadable and ensure skips
    lab.artifact_store.save(
        "eeg_manifold",
        key,
        {"times": np.linspace(0, 1, 5), "embedding": np.zeros((5, 2)), "component_names": ["PC1", "PC2"], "n_windows": 5},
        xdf_path=xdf,
    )
    cov2 = lab.coverage(node_id="eeg_manifold")
    assert xdf.name in (cov2.get("loadable_sessions") or [])
    out2 = lab.ensure_computed("eeg_manifold")
    assert out2.get("skipped") is True


def test_batch_lab_window_smoke(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    svc = build_populated_sample_service(tmp_path)
    day_recs = [r for r in svc.day_records(SAMPLE_ANCHOR_DAY) if r.get("kind") == "session"]
    lab = BatchLabContext.from_service(svc, selection=day_recs)
    # Point artifact store at tmp so we don't touch real disk
    lab.artifact_store = BatchArtifactStore(root=tmp_path / "arts")
    # Seed a fake manifold artifact for first session so viewer has something
    xdf = Path(str(day_recs[0]["xdf_path"]))
    xdf.parent.mkdir(parents=True, exist_ok=True)
    if not xdf.is_file():
        xdf.write_bytes(b"XDF:")
    # Record provenance + artifact with a synthetic key
    key = "f" * 16
    svc.session_catalog.record_computation(xdf, node_id="eeg_manifold", cache_key_hex=key, params_json="{}")
    lab.artifact_store.save(
        "eeg_manifold",
        key,
        {
            "times": np.linspace(0, 5, 30),
            "embedding": np.column_stack([np.sin(np.linspace(0, 6, 30)), np.cos(np.linspace(0, 6, 30)), np.linspace(-1, 1, 30)]),
            "component_names": ["PC1", "PC2", "PC3"],
            "n_windows": 30,
            "config_dict": {"method": "pca"},
        },
        xdf_path=xdf,
    )
    # Monkeypatch lookup to use our key by writing expected-compatible coverage is hard;
    # instead load_result falls back to latest provenance key — we recorded one.
    win = BatchLabWindow(lab)
    win.show()
    app.processEvents()
    assert win.session_list.count() == len(day_recs)
    win.refresh_all()
    app.processEvents()
    loaded = lab.load_result(xdf, "eeg_manifold")
    assert loaded is not None
    assert "embedding" in loaded
    win.close()
    app.processEvents()
