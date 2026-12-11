"""Shared fixtures for behavior-video tests: synthetic feature tables and a synthetic moving-rectangle video."""

from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence

import numpy as np
import pandas as pd
import pytest

T0_UNIX = 1796673600.0  # 2026-12-07 12:00:00 America/Los_Angeles (20:00 UTC)


def build_features(t_rel: Sequence[float], t0: float = T0_UNIX, extractor_ids: Sequence[str] = ("yolo_objects", "yolo_pose", "mediapipe_hands_face", "motion_energy"), video_path: Optional[str] = "synthetic.mkv", **columns: Any) -> pd.DataFrame:
    """Feature table like ``BehaviorStore.load_video_features`` output (``t_unix`` + per-extractor columns)."""
    t_rel = np.asarray(t_rel, dtype=float)
    df = pd.DataFrame({"frame_idx": np.arange(len(t_rel)), "t_rel_s": t_rel, "t_unix": t0 + t_rel})
    for name, values in columns.items():
        df[name] = np.full(len(t_rel), values, dtype=object if isinstance(values, str) else float) if np.ndim(values) == 0 else np.asarray(values)
    ## END for name, values in columns.items()...

    if video_path is not None:
        df["video_path"] = video_path
    df.attrs["extractor_ids"] = list(extractor_ids)
    return df


@pytest.fixture
def make_features() -> Callable[..., pd.DataFrame]:
    return build_features


def write_moving_rect_video(path: Path, fps: float = 30.0, n_frames: int = 180, size: tuple = (320, 240), static_frames: int = 90) -> Dict[str, Any]:
    """MJPG .avi: a white rectangle that is static for ``static_frames`` frames, then moves 2 px/frame to the right (stays in frame)."""
    import cv2

    w, h = size
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), float(fps), (w, h))
    if not writer.isOpened():
        pytest.skip("cv2.VideoWriter (MJPG) unavailable")
    for i in range(n_frames):
        frame = np.zeros((h, w, 3), dtype=np.uint8)
        x = 20 + max(0, i - static_frames) * 2
        cv2.rectangle(frame, (x, 80), (x + 60, 160), (255, 255, 255), thickness=-1)
        writer.write(frame)
    ## END for i in range(n_frames)...

    writer.release()
    return {"path": path, "fps": fps, "n_frames": n_frames, "size": size, "static_frames": static_frames}


@pytest.fixture
def synthetic_video(tmp_path: Path) -> Dict[str, Any]:
    pytest.importorskip("cv2")
    return write_moving_rect_video(tmp_path / "CAM_2026-12-07T120000.avi")
