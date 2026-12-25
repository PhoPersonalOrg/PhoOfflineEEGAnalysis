"""mEYE ONNX loader and per-frame pupil inference."""

from __future__ import annotations

import os
import shutil
import threading
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import numpy as np

MEYE_MODEL_NAME = "meye-2022-01-24.onnx"
_LOCK = threading.Lock()
_SESSION = None
_SESSION_PATH: Optional[Path] = None


def models_cache_dir() -> Path:
    """``PHO_EYE_MODELS_DIR`` or ``<repo>/output/eye_video/models``."""
    env = os.environ.get("PHO_EYE_MODELS_DIR", "").strip()
    if env:
        root = Path(env)
    else:
        from phoofflineeeganalysis.offline_data_manager.app_paths import default_repo_root

        root = default_repo_root().joinpath("output", "eye_video", "models")
    root.mkdir(parents=True, exist_ok=True)
    return root


def sibling_meye_model_path() -> Path:
    from phoofflineeeganalysis.offline_data_manager.app_paths import default_repo_root

    return default_repo_root().parents[2].joinpath("EyeTracking", "meye", "models", MEYE_MODEL_NAME)


def resolve_meye_model_path() -> Path:
    """Search ``PHO_EYE_MEYE_MODEL``, the cache dir, then the sibling EyeTracking/meye checkout."""
    env = os.environ.get("PHO_EYE_MEYE_MODEL", "").strip()
    candidates = []
    if env:
        candidates.append(Path(env))
    cache_path = models_cache_dir().joinpath(MEYE_MODEL_NAME)
    candidates.append(cache_path)
    candidates.append(sibling_meye_model_path())
    for cand in candidates:
        if cand.is_file():
            if cand.resolve() != cache_path.resolve():
                try:
                    shutil.copy2(cand, cache_path)
                    return cache_path
                except OSError:
                    return cand
            return cand
    ## END for cand in candidates...

    raise FileNotFoundError(f"mEYE ONNX model not found. Set PHO_EYE_MEYE_MODEL or place {MEYE_MODEL_NAME} in {models_cache_dir()}")


def get_meye_session():
    """Cached ONNX Runtime session for the mEYE pupil model."""
    global _SESSION, _SESSION_PATH
    import onnxruntime as ort

    path = resolve_meye_model_path()
    with _LOCK:
        if _SESSION is not None and _SESSION_PATH == path:
            return _SESSION
        providers = ["CPUExecutionProvider"]
        available = set(ort.get_available_providers())
        if "CUDAExecutionProvider" in available:
            providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        _SESSION = ort.InferenceSession(str(path), providers=providers)
        _SESSION_PATH = path
        return _SESSION


def preprocess_eye_crop(crop_bgr: np.ndarray, size: int = 128) -> np.ndarray:
    """Grayscale resize to model input ``(1, size, size, 1)`` float32 in 0..1."""
    import cv2

    if crop_bgr.ndim == 3:
        gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
    else:
        gray = crop_bgr
    resized = cv2.resize(gray, (int(size), int(size)), interpolation=cv2.INTER_AREA)
    arr = resized.astype(np.float32) / 255.0
    return arr[None, :, :, None]


def nms_largest_blob(mask: np.ndarray) -> np.ndarray:
    from scipy.ndimage import label

    labels, n = label(mask)
    if n <= 1:
        return mask
    counts = np.bincount(labels.ravel())
    counts[0] = 0
    keep = int(np.argmax(counts))
    out = mask.copy()
    out[labels != keep] = 0
    return out


def metrics_from_mask(mask: np.ndarray, thr: float = 0.5) -> Tuple[float, float, float]:
    """Return ``(pupil_x, pupil_y, pupil_area)`` in mask pixel coordinates."""
    from scipy.ndimage import center_of_mass

    binary = np.asarray(mask).squeeze() > float(thr)
    binary = nms_largest_blob(binary.astype(np.uint8))
    area = float(binary.sum())
    if area <= 0:
        return (float("nan"), float("nan"), 0.0)
    cy, cx = center_of_mass(binary)
    return (float(cx), float(cy), area)


def predict_crop(crop_bgr: np.ndarray, *, thr: float = 0.5) -> Dict[str, float]:
    """Run mEYE on one square crop. Coordinates are in crop pixels."""
    session = get_meye_session()
    inp = preprocess_eye_crop(crop_bgr, size=128)
    input_name = session.get_inputs()[0].name
    outputs = session.run(None, {input_name: inp})
    mask = np.asarray(outputs[0])
    tags = np.asarray(outputs[1]).reshape(-1)
    eye_prob = float(tags[0]) if tags.size > 0 else float("nan")
    blink_prob = float(tags[1]) if tags.size > 1 else float("nan")
    mx, my, area_model = metrics_from_mask(mask, thr=thr)
    h, w = crop_bgr.shape[:2]
    scale_x = float(w) / 128.0
    scale_y = float(h) / 128.0
    area = area_model * scale_x * scale_y
    return {
        "pupil_x": mx * scale_x if np.isfinite(mx) else float("nan"),
        "pupil_y": my * scale_y if np.isfinite(my) else float("nan"),
        "pupil_area": float(area),
        "eye_prob": eye_prob,
        "blink_prob": blink_prob,
    }


__all__ = ["MEYE_MODEL_NAME", "models_cache_dir", "resolve_meye_model_path", "get_meye_session", "preprocess_eye_crop", "predict_crop", "metrics_from_mask"]
