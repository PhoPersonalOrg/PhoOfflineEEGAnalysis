"""Synthetic-video tests: frame timing, motion energy, end-to-end pipeline + cache; model smoke tests skip without backends."""

import numpy as np
import pandas as pd
import pytest

from phoofflineeeganalysis.behavior_video.extractors import get_extractor
from phoofflineeeganalysis.behavior_video.frame_source import FrameSource
from phoofflineeeganalysis.behavior_video.model_backends import backend_available, models_cache_dir
from phoofflineeeganalysis.behavior_video.pipeline import BehaviorVideoPipeline
from phoofflineeeganalysis.behavior_video.store import BehaviorStore

T0 = 1796673600.0  # 2026-12-07 12:00:00 America/Los_Angeles


def test_frame_source_timing(synthetic_video):
    src = FrameSource(synthetic_video["path"], start_unix=T0, sample_fps=5.0)
    info = src.open()
    assert info.fps == pytest.approx(30.0) and (info.width, info.height) == (320, 240)
    frames = list(src.iter_frames())
    assert len(frames) == src.expected_num_samples() == 30
    idx = np.array([f[0] for f in frames])
    t_rel = np.array([f[1] for f in frames])
    t_unix = np.array([f[2] for f in frames])
    np.testing.assert_array_equal(idx, np.arange(0, 180, 6))
    np.testing.assert_allclose(t_rel, idx / 30.0)
    np.testing.assert_allclose(t_unix, T0 + t_rel)


def test_frame_source_duration_hint_rescales_and_max_duration(synthetic_video):
    src = FrameSource(synthetic_video["path"], start_unix=T0, sample_fps=5.0, duration_hint_s=6.6, resize_max=160)
    info = src.open()
    assert info.time_scale == pytest.approx(1.1)
    assert (info.resized_width, info.resized_height) == (160, 120) and info.norm_scale == 160
    batches = list(src.iter_batches(batch_size=8))
    assert [len(b) for b in batches] == [8, 8, 8, 6]
    assert batches[0].frames[0].shape == (120, 160, 3)
    assert batches[-1].t_rel_s[-1] == pytest.approx(174 / 30.0 * 1.1)
    assert len(list(FrameSource(synthetic_video["path"], start_unix=T0, sample_fps=5.0, max_duration_s=2.0).iter_frames())) == 10


def test_motion_energy_detects_moving_rectangle(synthetic_video):
    ext = get_extractor("motion_energy")
    params = ext.merge_params({"use_person_mask": False})
    src = FrameSource(synthetic_video["path"], start_unix=T0, sample_fps=5.0)
    info = src.open()
    ext.begin(info, params)
    rows, t_rel = [], []
    for batch in src.iter_batches(batch_size=7):
        rows.extend(ext.process_batch(batch, params))
        t_rel.extend(batch.t_rel_s.tolist())
    ## END for batch in src.iter_batches(batch_size=7)...

    ext.end()
    df = pd.DataFrame(rows).assign(t_rel_s=t_rel)
    assert np.isnan(df["motion_diff_mean"].iloc[0])
    static = df.loc[(df["t_rel_s"] > 0) & (df["t_rel_s"] < 2.9)]
    moving = df.loc[df["t_rel_s"] > 3.2]
    assert static["motion_diff_mean"].max() < 0.002
    assert moving["motion_diff_mean"].min() > 5 * max(static["motion_diff_mean"].max(), 1e-4)
    assert moving["motion_flow_mag_mean"].mean() > 10 * max(static["motion_flow_mag_mean"].mean(), 1e-4)
    assert df["motion_flow_mag_person"].isna().all()


def _motion_only_pipeline(tmp_path):
    recipe = {"enabled_extractors": ["motion_energy"], "enabled_detectors": ["movement"], "params_by_extractor": {"motion_energy": {"use_person_mask": False}},
              "params_by_detector": {"movement": {"bin_s": 1.0, "min_duration_s": 0.0}}, "sample_fps": 5.0, "output_root": str(tmp_path)}
    return BehaviorVideoPipeline(recipe=recipe, store=BehaviorStore(tmp_path))


def test_pipeline_end_to_end_with_cache(tmp_path, synthetic_video):
    pipe = _motion_only_pipeline(tmp_path / "bv")
    p = synthetic_video["path"]
    rows = pd.DataFrame([{"video_path": str(p), "start_datetime": "2026-12-07T12:00:00-08:00", "duration_sec": 6.0, "fps": 30.0, "file_size": p.stat().st_size, "mtime": p.stat().st_mtime, "category": "WebcamRecordings"}])
    job = pipe.job_from_row(rows.iloc[0])
    assert job.start_unix == pytest.approx(T0)
    assert pipe.missing_extractors(job) == ["motion_energy"]

    res = pipe.detect_day("2026-12-07", rows=rows)
    assert res.status == "computed" and res.n_videos == 1 and res.detector_errors == {}
    assert res.summary["n_samples"] == 30
    assert set(res.intervals["label"]) <= {"still", "active", "fidgeting"} and "active" in set(res.intervals["label"])
    assert (res.intervals["video_path"] == str(p)).all()
    assert pipe.missing_extractors(job) == []

    intervals, timeseries, manifest = pipe.store.load_day("2026-12-07")
    assert len(intervals) == len(res.intervals) and len(timeseries) > 0
    assert manifest["videos"] == [str(p)] and "movement" in manifest["detectors"]

    cached = pipe.ensure_video_features(job)
    assert cached.computed_extractors == [] and cached.cached_extractors == ["motion_energy"]
    retuned = _motion_only_pipeline(tmp_path / "bv")
    retuned.recipe["params_by_detector"]["movement"]["bin_s"] = 2.0
    res2 = retuned.detect_day("2026-12-07", rows=rows, compute_missing=False)
    assert res2.status == "computed" and res2.summary["n_samples"] == 30

    other_day = pipe.detect_day("2026-12-08", rows=rows)
    assert other_day.status == "empty"


def test_pipeline_cancel(tmp_path, synthetic_video):
    import threading

    from phoofflineeeganalysis.behavior_video.pipeline import BehaviorCancelled

    pipe = _motion_only_pipeline(tmp_path / "bv")
    p = synthetic_video["path"]
    job = pipe.job_from_row({"video_path": str(p), "start_datetime": "2026-12-07T12:00:00-08:00", "duration_sec": 6.0})
    ev = threading.Event()
    ev.set()
    with pytest.raises(BehaviorCancelled):
        pipe.ensure_video_features(job, cancel_event=ev)


# ---------------------------------------------------------------- model-backed smoke tests (skipped without backends / weights)

def _require_yolo_weights(name):
    if not backend_available("ultralytics"):
        pytest.skip("ultralytics not installed")
    if not (models_cache_dir() / name).exists():
        pytest.skip(f"{name} not in models cache (avoid downloads in tests)")


def test_yolo_objects_on_blank_frames(tmp_path, synthetic_video):
    _require_yolo_weights("yolo11n.pt")
    ext = get_extractor("yolo_objects")
    params = ext.merge_params({"device": "cpu"})
    src = FrameSource(synthetic_video["path"], start_unix=T0, sample_fps=2.0)
    info = src.open()
    ext.begin(info, params)
    batch = next(iter(src.iter_batches(batch_size=4)))
    rows = ext.process_batch(batch, params)
    ext.end()
    assert len(rows) == 4
    assert all(r["person_count"] == 0 for r in rows)
    assert "person_box" in batch.shared and len(batch.shared["person_box"]) == 4


def test_mediapipe_on_blank_frames(synthetic_video):
    if not backend_available("mediapipe"):
        pytest.skip("mediapipe not installed")
    if not ((models_cache_dir() / "hand_landmarker.task").exists() and (models_cache_dir() / "face_landmarker.task").exists()):
        pytest.skip("MediaPipe .task models not in models cache")
    ext = get_extractor("mediapipe_hands_face")
    params = ext.merge_params({"run_only_when_person_present": False})
    src = FrameSource(synthetic_video["path"], start_unix=T0, sample_fps=2.0)
    info = src.open()
    ext.begin(info, params)
    try:
        batch = next(iter(src.iter_batches(batch_size=3)))
        rows = ext.process_batch(batch, params)
    finally:
        ext.end()
    assert len(rows) == 3
    assert all(r["hands_count"] == 0 and not r["face_present"] for r in rows)
