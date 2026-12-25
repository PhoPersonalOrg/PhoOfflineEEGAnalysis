"""Eye-video sidecar metadata: pupil CSV import and camera-kind classification."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Optional, Union

import numpy as np
import pandas as pd

from phoofflineeeganalysis.offline_data_manager.video_ingest_helpers import is_usb_eyecam_filename

_TF_TENSOR_RE = re.compile(r"tf\.Tensor\(\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)", re.IGNORECASE)
PUPIL_CSV_COLUMNS = ("frameN", "pupilSize", "pupCntr_x", "pupCntr_y", "eyeProb", "blinkProb", "processedPupil")


def pupil_csv_path_for(video_path: Union[str, Path]) -> Path:
    """``clip.mkv`` -> ``clip_pupil.csv`` next to the video."""
    path = Path(video_path)
    return path.with_name(f"{path.stem}_pupil.csv")


def camera_kind_for(video_path: Union[str, Path], width: Optional[int] = None, height: Optional[int] = None) -> str:
    """Classify an eye clip as ``usb_eyecam``, ``ir_crop_176``, or ``visible_closeup_640``."""
    path = Path(video_path)
    if is_usb_eyecam_filename(path):
        return "usb_eyecam"
    w = int(width) if width else 0
    h = int(height) if height else 0
    if w == 176 and h == 176:
        return "ir_crop_176"
    if w == 640 and h == 480:
        return "visible_closeup_640"
    if w > 0 and h > 0 and w == h:
        return "ir_crop_176"
    return "visible_closeup_640"


def parse_csv_number(value: Any) -> float:
    """Parse a CSV cell, including old notebook ``tf.Tensor(0.84, shape=(), dtype=float32)`` strings."""
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return float("nan")
    if isinstance(value, (int, float, np.integer, np.floating)):
        return float(value)
    text = str(value).strip()
    if not text or text.lower() in ("nan", "none", "null"):
        return float("nan")
    m = _TF_TENSOR_RE.search(text)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            return float("nan")
    try:
        return float(text)
    except ValueError:
        return float("nan")


def load_pupil_csv(csv_path: Union[str, Path]) -> pd.DataFrame:
    """Load an mEYE ``*_pupil.csv`` into numeric columns used by the meye_onnx extractor."""
    path = Path(csv_path)
    df = pd.read_csv(path)
    out = pd.DataFrame()
    out["frameN"] = pd.to_numeric(df["frameN"], errors="coerce") if "frameN" in df.columns else np.arange(1, len(df) + 1)
    for src, dst in (("pupilSize", "pupil_area"), ("pupCntr_x", "pupil_x"), ("pupCntr_y", "pupil_y"), ("eyeProb", "eye_prob"), ("blinkProb", "blink_prob"), ("processedPupil", "processed_pupil")):
        if src in df.columns:
            out[dst] = [parse_csv_number(v) for v in df[src].tolist()]
        else:
            out[dst] = np.nan
    ## END for src, dst in ...

    out["frame_idx"] = (out["frameN"].fillna(0).astype(int) - 1).clip(lower=0)
    return out


def pupil_csv_covers_video(csv_df: pd.DataFrame, n_frames: int, min_frac: float = 0.8) -> bool:
    """True when the CSV has enough rows to stand in for a full-clip mEYE pass."""
    if csv_df is None or csv_df.empty:
        return False
    if n_frames <= 0:
        return len(csv_df) >= 2
    return len(csv_df) >= max(2, int(round(float(n_frames) * float(min_frac))))


def eye_video_metadata(video_path: Union[str, Path], *, width: Optional[int] = None, height: Optional[int] = None, fps: Optional[float] = None, duration_sec: Optional[float] = None) -> Dict[str, Any]:
    path = Path(video_path)
    csv_path = pupil_csv_path_for(path)
    return {
        "video_path": str(path),
        "camera_kind": camera_kind_for(path, width=width, height=height),
        "width": width,
        "height": height,
        "fps": fps,
        "duration_sec": duration_sec,
        "pupil_csv": str(csv_path) if csv_path.is_file() else None,
    }


__all__ = ["pupil_csv_path_for", "camera_kind_for", "parse_csv_number", "load_pupil_csv", "pupil_csv_covers_video", "eye_video_metadata", "PUPIL_CSV_COLUMNS"]
