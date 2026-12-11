"""Lazy loaders for pre-trained models (Ultralytics YOLO, MediaPipe Tasks). All heavy imports are deferred."""

from __future__ import annotations

import importlib.util
import os
import threading
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

DEFAULT_YOLO_DETECT_WEIGHTS = "yolo11n.pt"
DEFAULT_YOLO_POSE_WEIGHTS = "yolo11n-pose.pt"

MEDIAPIPE_MODEL_URLS: Dict[str, str] = {
    "hand_landmarker.task": "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task",
    "face_landmarker.task": "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/latest/face_landmarker.task",
}

_LOCK = threading.Lock()
_YOLO_CACHE: Dict[Tuple[str, str], Any] = {}


def backend_available(name: str) -> bool:
    """``name`` in {'ultralytics', 'mediapipe', 'torch'}."""
    return importlib.util.find_spec(name) is not None


def models_cache_dir() -> Path:
    """``PHO_BEHAVIOR_MODELS_DIR`` or ``<repo>/output/behavior_video/models``."""
    env = os.environ.get("PHO_BEHAVIOR_MODELS_DIR", "").strip()
    if env:
        root = Path(env)
    else:
        from phoofflineeeganalysis.offline_data_manager.app_paths import default_repo_root

        root = default_repo_root().joinpath("output", "behavior_video", "models")
    root.mkdir(parents=True, exist_ok=True)
    return root


def resolve_device(preference: Optional[str] = "auto") -> str:
    """Return ``'cuda:0'`` when available (and requested), else ``'cpu'``."""
    pref = str(preference or "auto").strip().lower()
    if pref not in ("auto", "cuda", "gpu") and pref != "":
        return pref
    if not backend_available("torch"):
        return "cpu"
    import torch

    return "cuda:0" if torch.cuda.is_available() else "cpu"


def _get_yolo(weights: str, device: str) -> Any:
    from ultralytics import YOLO

    key = (weights, device)
    with _LOCK:
        model = _YOLO_CACHE.get(key)
        if model is None:
            weights_path = Path(weights)
            if not weights_path.is_absolute():
                weights_path = models_cache_dir().joinpath(weights)
            if weights_path.exists():
                model = YOLO(str(weights_path))
            else:
                prev_cwd = os.getcwd()
                os.chdir(str(weights_path.parent))
                try:
                    model = YOLO(weights_path.name)
                finally:
                    os.chdir(prev_cwd)
            model.to(device)
            _YOLO_CACHE[key] = model
    return model


def get_yolo_detector(weights: str = DEFAULT_YOLO_DETECT_WEIGHTS, device: Optional[str] = "auto") -> Any:
    return _get_yolo(weights, resolve_device(device))


def get_yolo_pose(weights: str = DEFAULT_YOLO_POSE_WEIGHTS, device: Optional[str] = "auto") -> Any:
    return _get_yolo(weights, resolve_device(device))


def ensure_mediapipe_model(name: str) -> Path:
    """Download a MediaPipe ``.task`` bundle into the models cache dir (once)."""
    dest = models_cache_dir().joinpath(name)
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    url = MEDIAPIPE_MODEL_URLS.get(name)
    if url is None:
        raise KeyError(f"Unknown MediaPipe model {name!r}; known={list(MEDIAPIPE_MODEL_URLS)}")
    tmp = dest.with_suffix(dest.suffix + ".part")
    with _LOCK:
        if not dest.exists():
            urllib.request.urlretrieve(url, str(tmp))
            tmp.replace(dest)
    return dest


def get_mediapipe_hands(num_hands: int = 2, min_detection_confidence: float = 0.4, min_tracking_confidence: float = 0.4) -> Any:
    """New ``HandLandmarker`` in VIDEO running mode (one instance per video; caller must ``close()``)."""
    from mediapipe.tasks.python import BaseOptions, vision

    options = vision.HandLandmarkerOptions(base_options=BaseOptions(model_asset_path=str(ensure_mediapipe_model("hand_landmarker.task"))), running_mode=vision.RunningMode.VIDEO, num_hands=int(num_hands), min_hand_detection_confidence=float(min_detection_confidence), min_tracking_confidence=float(min_tracking_confidence))
    return vision.HandLandmarker.create_from_options(options)


def get_mediapipe_face(num_faces: int = 1, min_detection_confidence: float = 0.4, output_transformation_matrix: bool = True) -> Any:
    """New ``FaceLandmarker`` in VIDEO running mode (one instance per video; caller must ``close()``)."""
    from mediapipe.tasks.python import BaseOptions, vision

    options = vision.FaceLandmarkerOptions(base_options=BaseOptions(model_asset_path=str(ensure_mediapipe_model("face_landmarker.task"))), running_mode=vision.RunningMode.VIDEO, num_faces=int(num_faces), min_face_detection_confidence=float(min_detection_confidence), output_facial_transformation_matrixes=bool(output_transformation_matrix))
    return vision.FaceLandmarker.create_from_options(options)


__all__ = ["DEFAULT_YOLO_DETECT_WEIGHTS", "DEFAULT_YOLO_POSE_WEIGHTS", "MEDIAPIPE_MODEL_URLS", "backend_available", "models_cache_dir", "resolve_device", "get_yolo_detector", "get_yolo_pose", "ensure_mediapipe_model", "get_mediapipe_hands", "get_mediapipe_face"]
