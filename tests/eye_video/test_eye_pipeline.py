"""Classical ellipse, mEYE smoke, and pipeline/store roundtrip on a synthetic pupil video."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from phoofflineeeganalysis.eye_video.extractors.classical_ellipse import track_pupil_ellipse
from phoofflineeeganalysis.eye_video.meye_backend import resolve_meye_model_path
from phoofflineeeganalysis.eye_video.pipeline import EyeVideoPipeline
from phoofflineeeganalysis.eye_video.store import EyeStore
from phoofflineeeganalysis.offline_data_manager.media_catalog import MediaCatalog

T0 = 1796673600.0  # 2026-12-07 12:00:00 America/Los_Angeles


def _write_pupil_video(path: Path, n_frames: int = 20, size: tuple = (176, 176)) -> None:
    cv2 = pytest.importorskip("cv2")
    w, h = size
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10.0, (w, h))
    if not writer.isOpened():
        pytest.skip("cv2.VideoWriter unavailable")
    for i in range(n_frames):
        frame = np.full((h, w, 3), 180, dtype=np.uint8)
        radius = 18 + (i % 3)
        cv2.circle(frame, (w // 2, h // 2), radius, (20, 20, 20), thickness=-1)
        writer.write(frame)
    ## END for i in range(n_frames)...

    writer.release()


def test_classical_ellipse_on_synthetic_dark_circle() -> None:
    pytest.importorskip("cv2")
    frame = np.full((176, 176, 3), 190, dtype=np.uint8)
    import cv2
    cv2.circle(frame, (88, 90), 22, (15, 15, 15), thickness=-1)
    pred = track_pupil_ellipse(frame)
    assert pred["ellipse_confidence"] > 0.5
    assert pred["ellipse_diameter"] == pytest.approx(44.0, abs=12.0)
    assert pred["ellipse_x"] == pytest.approx(88.0, abs=8.0)
    assert pred["ellipse_y"] == pytest.approx(90.0, abs=8.0)


def test_meye_onnx_smoke() -> None:
    try:
        resolve_meye_model_path()
    except FileNotFoundError:
        pytest.skip("mEYE ONNX model not found")
    pytest.importorskip("onnxruntime")
    from phoofflineeeganalysis.eye_video.meye_backend import predict_crop
    import cv2

    frame = np.full((128, 128, 3), 180, dtype=np.uint8)
    cv2.circle(frame, (64, 64), 20, (20, 20, 20), thickness=-1)
    pred = predict_crop(frame)
    assert "pupil_area" in pred and "eye_prob" in pred and "blink_prob" in pred
    assert np.isfinite(pred["eye_prob"])


def test_pipeline_store_roundtrip(tmp_path: Path) -> None:
    video = tmp_path / "2026-12-07 12-00-00.avi"
    _write_pupil_video(video)
    catalog = MediaCatalog(tmp_path / "video_catalog.sqlite")
    catalog.upsert_video(video_path=video, category="EyeRecordings", source_root=tmp_path, start_datetime=pd.Timestamp("2026-12-07T12:00:00").to_pydatetime(), duration_sec=2.0, fps=10.0, width=176, height=176, file_size=video.stat().st_size, mtime=video.stat().st_mtime, format_hint="eyetrackvr")
    store = EyeStore(tmp_path / "eye_out")
    pipe = EyeVideoPipeline(recipe={"sample_fps": 10.0, "enabled_extractors": ["classical_ellipse"], "enabled_detectors": ["pupil", "eye_open"], "import_pupil_csv": False, "output_root": str(store.root)}, store=store, catalog=catalog)
    rows = pipe.catalog_video_rows()
    result = pipe.run_videos(rows, force=True)
    assert result["n_videos"] == 1
    assert result["n_failed"] == 0
    days = list(result["days"].values())
    assert days
    loaded_iv, loaded_ts, manifest = store.load_day(days[0].day)
    assert manifest.get("day") == days[0].day
    assert loaded_ts is not None
