"""Square ROI selection for eye close-ups (full frame when already square)."""

from __future__ import annotations

from typing import Optional, Tuple

import numpy as np


def square_roi_box(frame: np.ndarray, *, dark_percentile: float = 18.0, min_area_frac: float = 0.01) -> Tuple[int, int, int, int]:
    """Return ``(x0, y0, x1, y1)`` square crop. Square frames use the full image.

    Non-square frames search for the darkest circular iris/pupil region and fall back to a center crop.
    Near-black frames (USB EyeCam startup) also fall back to the center crop.
    """
    if frame is None or frame.size == 0:
        return (0, 0, 1, 1)
    h, w = frame.shape[:2]
    side = int(min(h, w))
    if side <= 0:
        return (0, 0, max(w, 1), max(h, 1))
    if w == h:
        return (0, 0, w, h)
    gray = _as_gray(frame)
    if float(np.mean(gray)) < 8.0:
        return _center_box(w, h, side)
    found = _dark_circle_box(gray, side=side, dark_percentile=dark_percentile, min_area_frac=min_area_frac)
    return found if found is not None else _center_box(w, h, side)


def crop_square_roi(frame: np.ndarray, box: Optional[Tuple[int, int, int, int]] = None) -> Tuple[np.ndarray, Tuple[int, int, int, int]]:
    """Crop *frame* to a square ROI; returns ``(crop, box)``."""
    roi = box if box is not None else square_roi_box(frame)
    x0, y0, x1, y1 = roi
    crop = frame[y0:y1, x0:x1]
    if crop.size == 0:
        return frame, (0, 0, frame.shape[1], frame.shape[0])
    return crop, roi


def _as_gray(frame: np.ndarray) -> np.ndarray:
    import cv2

    if frame.ndim == 2:
        return frame
    return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)


def _center_box(width: int, height: int, side: int) -> Tuple[int, int, int, int]:
    x0 = max(0, (width - side) // 2)
    y0 = max(0, (height - side) // 2)
    return (x0, y0, x0 + side, y0 + side)


def _dark_circle_box(gray: np.ndarray, *, side: int, dark_percentile: float, min_area_frac: float) -> Optional[Tuple[int, int, int, int]]:
    import cv2

    blur = cv2.GaussianBlur(gray, (9, 9), 0)
    thr = float(np.percentile(blur, dark_percentile))
    mask = (blur <= thr).astype(np.uint8) * 255
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    h, w = gray.shape[:2]
    min_area = float(min_area_frac) * float(h * w)
    best = None
    best_score = -1.0
    for cnt in contours:
        area = float(cv2.contourArea(cnt))
        if area < min_area:
            continue
        peri = float(cv2.arcLength(cnt, True))
        if peri <= 1e-6:
            continue
        circularity = float(4.0 * np.pi * area / (peri * peri))
        (cx, cy), radius = cv2.minEnclosingCircle(cnt)
        score = circularity * area
        if score > best_score:
            best_score = score
            best = (float(cx), float(cy), float(radius))
    ## END for cnt in contours...

    if best is None:
        return None
    cx, cy, radius = best
    half = int(max(side / 2.0, radius * 2.4))
    half = min(half, min(w, h) // 2)
    x0 = int(np.clip(round(cx) - half, 0, max(0, w - 2 * half)))
    y0 = int(np.clip(round(cy) - half, 0, max(0, h - 2 * half)))
    side_px = int(min(2 * half, w - x0, h - y0))
    if side_px < 16:
        return None
    return (x0, y0, x0 + side_px, y0 + side_px)


__all__ = ["square_roi_box", "crop_square_roi"]
