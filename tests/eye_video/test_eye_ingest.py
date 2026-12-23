"""Filename helpers, pupil CSV parsing, and USB EyeCam recategorization."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from phoofflineeeganalysis.eye_video.metadata import camera_kind_for, load_pupil_csv, parse_csv_number, pupil_csv_path_for
from phoofflineeeganalysis.offline_data_manager.media_catalog import MediaCatalog, SourceSpec
from phoofflineeeganalysis.offline_data_manager.video_ingest_helpers import format_hint_for_path, is_eyetrackvr_filename, is_usb_eyecam_filename


def test_usb_and_eyetrackvr_filename_hints() -> None:
    usb = Path("CAM_epocXEyeCamUSB_2026-06-21T163830.mkv")
    etvr = Path("2024-09-16 18-32-07.mkv")
    cam = Path("CAM_2026-06-21T084851.mkv")
    screen = Path("2023-06-12_17-32-51.mkv")
    assert is_usb_eyecam_filename(usb)
    assert is_eyetrackvr_filename(etvr)
    assert not is_eyetrackvr_filename(screen)
    assert format_hint_for_path(usb) == "epocx_eyecam"
    assert format_hint_for_path(etvr) == "eyetrackvr"
    assert format_hint_for_path(cam) == "cam"
    assert format_hint_for_path(screen) != "eyetrackvr"
    assert camera_kind_for(usb, width=640, height=480) == "usb_eyecam"
    assert camera_kind_for(etvr, width=176, height=176) == "ir_crop_176"


def test_parse_tf_tensor_and_pupil_csv(tmp_path: Path) -> None:
    assert parse_csv_number('tf.Tensor(0.8444175, shape=(), dtype=float32)') == pytest.approx(0.8444175)
    csv_path = tmp_path / "2024-09-16 18-32-07_pupil.csv"
    csv_path.write_text(
        "frameN,pupilSize,pupCntr_x,pupCntr_y,eyeProb,blinkProb\n"
        '1,12.5,65.0,82.0,"tf.Tensor(0.84, shape=(), dtype=float32)","tf.Tensor(0.02, shape=(), dtype=float32)"\n'
        "2,,65.0,82.0,0.9,0.01\n",
        encoding="utf-8",
    )
    df = load_pupil_csv(csv_path)
    assert list(df["frame_idx"]) == [0, 1]
    assert df.loc[0, "pupil_area"] == pytest.approx(12.5)
    assert df.loc[0, "eye_prob"] == pytest.approx(0.84)
    assert np.isnan(df.loc[1, "pupil_area"])
    assert pupil_csv_path_for(tmp_path / "2024-09-16 18-32-07.mkv").name == "2024-09-16 18-32-07_pupil.csv"


def _write_tiny_video(path: Path, size: tuple = (64, 48)) -> None:
    cv2 = pytest.importorskip("cv2")
    w, h = size
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10.0, (w, h))
    if not writer.isOpened():
        pytest.skip("cv2.VideoWriter unavailable")
    frame = np.zeros((h, w, 3), dtype=np.uint8)
    writer.write(frame)
    writer.release()


def test_usb_eyecam_ingest_recategorized_as_eye_recordings(tmp_path: Path) -> None:
    webcam = tmp_path / "REC_continuous_video_recorder"
    webcam.mkdir()
    video = webcam / "CAM_epocXEyeCamUSB_2026-06-21T163830.avi"
    _write_tiny_video(video)
    catalog = MediaCatalog(tmp_path / "video_catalog.sqlite")
    catalog.discover_and_upsert([SourceSpec(category="WebcamRecordings", path=webcam, recursive=False)], skip_incomplete=False, min_age_s=0.0)
    df = catalog.load_videos_df(parse_datetimes=False)
    assert len(df) == 1
    assert df.iloc[0]["category"] == "EyeRecordings"
    assert df.iloc[0]["format_hint"] == "epocx_eyecam"


def test_176_crop_in_webcam_folder_recategorized_as_eye_recordings(tmp_path: Path) -> None:
    webcam = tmp_path / "WebcamRecordings"
    webcam.mkdir()
    video = webcam / "2024-09-04 11-35-54.avi"
    _write_tiny_video(video, size=(176, 176))
    catalog = MediaCatalog(tmp_path / "video_catalog.sqlite")
    catalog.discover_and_upsert([SourceSpec(category="WebcamRecordings", path=webcam, recursive=False)], skip_incomplete=False, min_age_s=0.0)
    df = catalog.load_videos_df(parse_datetimes=False)
    assert len(df) == 1
    assert df.iloc[0]["category"] == "EyeRecordings"
    assert int(df.iloc[0]["width"]) == 176
    assert int(df.iloc[0]["height"]) == 176
