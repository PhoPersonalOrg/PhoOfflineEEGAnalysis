"""Classical OpenCV dark-pupil ellipse tracker."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Tuple

import numpy as np

from phoofflineeeganalysis.eye_video.extractors.base import FrameFeatureExtractor, register_extractor
from phoofflineeeganalysis.eye_video.postprocess import process_pupil_series
from phoofflineeeganalysis.eye_video.roi import crop_square_roi, square_roi_box


def track_pupil_ellipse(frame: np.ndarray, *, dark_percentile: float = 12.0, min_area: float = 20.0, blur_ksize: int = 7) -> Dict[str, float]:
    """Fit an ellipse to the darkest blob in a square eye crop. Coordinates are crop pixels."""
    import cv2

    empty = {"ellipse_diameter": float("nan"), "ellipse_x": float("nan"), "ellipse_y": float("nan"), "ellipse_axis_ratio": float("nan"), "ellipse_confidence": 0.0, "ellipse_area": float("nan")}
    if frame is None or frame.size == 0:
        return empty
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    if float(np.mean(gray)) < 8.0:
        return empty
    k = int(blur_ksize) if int(blur_ksize) % 2 == 1 else int(blur_ksize) + 1
    blur = cv2.GaussianBlur(gray, (k, k), 0)
    median = float(np.median(blur))
    thr = float(np.percentile(blur, dark_percentile))
    if thr >= median - 1.0:
        thr = float(blur.min() + 0.45 * (median - float(blur.min())))
    mask = (blur <= thr).astype(np.uint8) * 255
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return empty
    cnt = max(contours, key=cv2.contourArea)
    area = float(cv2.contourArea(cnt))
    if area < float(min_area):
        return empty
    if len(cnt) >= 5:
        (cx, cy), (axis_a, axis_b), _angle = cv2.fitEllipse(cnt)
    else:
        (cx, cy), radius = cv2.minEnclosingCircle(cnt)
        axis_a = axis_b = float(radius) * 2.0
    major = float(max(axis_a, axis_b))
    minor = float(min(axis_a, axis_b))
    diameter = 0.5 * (major + minor)
    ratio = (minor / major) if major > 1e-6 else float("nan")
    conf = float(np.clip(ratio if np.isfinite(ratio) else 0.0, 0.0, 1.0))
    return {"ellipse_diameter": diameter, "ellipse_x": float(cx), "ellipse_y": float(cy), "ellipse_axis_ratio": ratio, "ellipse_confidence": conf, "ellipse_area": area}


@register_extractor
class ClassicalEllipseExtractor(FrameFeatureExtractor):
    id = "classical_ellipse"
    version = "1"
    default_params: Dict[str, Any] = {"dark_percentile": 12.0, "min_area": 20.0, "blur_ksize": 7, "median_window": 7}
    description = "OpenCV dark-pupil threshold + ellipse fit (diameter, center, confidence)."

    def process_batch(self, batch, params: Mapping[str, Any]) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        for frame in batch.frames:
            box = square_roi_box(frame)
            crop, box = crop_square_roi(frame, box)
            pred = track_pupil_ellipse(crop, dark_percentile=float(params.get("dark_percentile", 12.0)), min_area=float(params.get("min_area", 20.0)), blur_ksize=int(params.get("blur_ksize", 7)))
            x0, y0, _, _ = box
            rows.append({
                "ellipse_diameter": pred["ellipse_diameter"],
                "ellipse_x": (pred["ellipse_x"] + x0) if np.isfinite(pred["ellipse_x"]) else float("nan"),
                "ellipse_y": (pred["ellipse_y"] + y0) if np.isfinite(pred["ellipse_y"]) else float("nan"),
                "ellipse_axis_ratio": pred["ellipse_axis_ratio"],
                "ellipse_confidence": pred["ellipse_confidence"],
                "ellipse_area": pred["ellipse_area"],
            })
        ## END for frame in batch.frames...

        return rows


def apply_ellipse_postprocess(df, params: Mapping[str, Any]):
    if df is None or df.empty or "ellipse_diameter" not in df.columns:
        return df
    out = df.copy()
    out["processed_ellipse_diameter"] = process_pupil_series(out["ellipse_diameter"].to_numpy(dtype=float), None, blink_thresh=1.1, median_window=int(params.get("median_window", 7)))
    return out
