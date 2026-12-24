"""Unit tests for Qt-free path classification used by Sources & Paths fields."""

from __future__ import annotations

from pathlib import Path

from phoofflineeeganalysis.offline_data_manager.ui.path_status import PathStatusKind, classify_path


def test_empty_path_is_empty() -> None:
    result = classify_path("   ", expect_dir=True, allow_create=True)
    assert result.kind == PathStatusKind.EMPTY


def test_windows_style_path_is_invalid_on_posix() -> None:
    drive = classify_path("E:/Dropbox/Recordings", expect_dir=True, allow_create=False, platform="linux")
    unc = classify_path(r"\\server\share\folder", expect_dir=True, allow_create=False, platform="darwin")
    backslash = classify_path(r"Users\pho\data", expect_dir=True, allow_create=False, platform="linux")
    assert drive.kind == PathStatusKind.INVALID
    assert unc.kind == PathStatusKind.INVALID
    assert backslash.kind == PathStatusKind.INVALID


def test_windows_illegal_and_reserved_names_are_invalid(tmp_path: Path) -> None:
    illegal = classify_path(str(tmp_path / "bad|name"), expect_dir=True, allow_create=True, platform="win32")
    reserved = classify_path(str(tmp_path / "CON"), expect_dir=False, allow_create=True, platform="win32")
    assert illegal.kind == PathStatusKind.INVALID
    assert reserved.kind == PathStatusKind.INVALID


def test_missing_creatable_vs_non_creatable(tmp_path: Path) -> None:
    missing = tmp_path / "new_cache_root" / "PICKLED"
    creatable = classify_path(str(missing), expect_dir=True, allow_create=True)
    blocked = classify_path(str(missing), expect_dir=True, allow_create=False)
    assert creatable.kind == PathStatusKind.CREATABLE
    assert blocked.kind == PathStatusKind.INACCESSIBLE


def test_extant_readable_dir_and_file(tmp_path: Path) -> None:
    folder = tmp_path / "recordings"
    folder.mkdir()
    db_file = tmp_path / "media.sqlite"
    db_file.write_text("sqlite", encoding="utf-8")
    dir_status = classify_path(str(folder), expect_dir=True, allow_create=False)
    file_status = classify_path(str(db_file), expect_dir=False, allow_create=True)
    assert dir_status.kind == PathStatusKind.OK
    assert file_status.kind == PathStatusKind.OK


def test_wrong_kind_is_invalid(tmp_path: Path) -> None:
    folder = tmp_path / "folder"
    folder.mkdir()
    db_file = tmp_path / "catalog.sqlite"
    db_file.write_text("sqlite", encoding="utf-8")
    file_field = classify_path(str(folder), expect_dir=False, allow_create=True)
    dir_field = classify_path(str(db_file), expect_dir=True, allow_create=False)
    assert file_field.kind == PathStatusKind.INVALID
    assert dir_field.kind == PathStatusKind.INVALID


def test_unreadable_path_is_inaccessible(tmp_path: Path, monkeypatch) -> None:
    folder = tmp_path / "locked"
    folder.mkdir()

    def _deny_access(_path, _mode) -> bool:
        return False

    monkeypatch.setattr("phoofflineeeganalysis.offline_data_manager.ui.path_status.os.access", _deny_access)
    result = classify_path(str(folder), expect_dir=True, allow_create=False)
    assert result.kind == PathStatusKind.INACCESSIBLE
