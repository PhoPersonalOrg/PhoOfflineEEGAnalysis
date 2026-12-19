"""Heuristic motion energy: frame differencing + Farneback optical flow on downscaled grayscale frames."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Tuple

import numpy as np

from phoofflineeeganalysis.behavior_video.extractors.base import FrameFeatureExtractor, register_extractor
from phoofflineeeganalysis.behavior_video.frame_source import FrameBatch, VideoInfo


@register_extractor
class MotionEnergyExtractor(FrameFeatureExtractor):
    """Per sampled frame (vs. the previous sampled frame):

    - ``motion_diff_mean``: mean |gray diff| / 255
    - ``motion_frac_changed``: fraction of pixels with |diff| > ``diff_threshold``
    - ``motion_flow_mag_mean``: mean optical-flow magnitude (in downscaled-frame widths per second)
    - ``motion_flow_mag_person``: same, restricted to the largest person box (needs ``yolo_objects``)
    """

    id = "motion_energy"
    version = "1"
    run_after = ("yolo_objects",)
    default_params: Dict[str, Any] = {"downscale_width": 160, "diff_threshold": 15, "use_optical_flow": True, "use_person_mask": True, "blur_ksize": 3}
    description = "Frame-difference and optical-flow motion energy (global and person-masked)."

    def __init__(self) -> None:
        self._prev_gray: Optional[np.ndarray] = None
        self._prev_t: Optional[float] = None


    def effective_requires(self, params: Mapping[str, Any]) -> Tuple[str, ...]:
        return ("yolo_objects",) if params.get("use_person_mask", True) else ()


    def begin(self, info: VideoInfo, params: Mapping[str, Any]) -> None:
        self._prev_gray = None
        self._prev_t = None


    def process_batch(self, batch: FrameBatch, params: Mapping[str, Any]) -> List[Dict[str, Any]]:
        import cv2

        width = int(params.get("downscale_width", 160))
        diff_thr = float(params.get("diff_threshold", 15))
        use_flow = bool(params.get("use_optical_flow", True))
        ksize = int(params.get("blur_ksize", 3))
        person_boxes = batch.shared.get("person_box") if params.get("use_person_mask", True) else None
        norm = batch.info.norm_scale
        rows: List[Dict[str, Any]] = []
        for i, frame in enumerate(batch.frames):
            h, w = frame.shape[:2]
            height = max(1, int(round(h * width / float(max(w, 1)))))
            gray = cv2.cvtColor(cv2.resize(frame, (width, height), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
            if ksize > 1:
                gray = cv2.GaussianBlur(gray, (ksize | 1, ksize | 1), 0)
            t = float(batch.t_rel_s[i])
            row: Dict[str, Any] = {"motion_diff_mean": np.nan, "motion_frac_changed": np.nan, "motion_flow_mag_mean": np.nan, "motion_flow_mag_person": np.nan}
            if self._prev_gray is not None and self._prev_gray.shape == gray.shape:
                dt = max(1e-3, t - (self._prev_t if self._prev_t is not None else t - 1.0))
                diff = cv2.absdiff(gray, self._prev_gray)
                row["motion_diff_mean"] = float(diff.mean()) / 255.0
                row["motion_frac_changed"] = float((diff > diff_thr).mean())
                if use_flow:
                    flow = cv2.calcOpticalFlowFarneback(self._prev_gray, gray, None, 0.5, 2, 9, 2, 5, 1.1, 0)
                    mag = np.sqrt(flow[..., 0] ** 2 + flow[..., 1] ** 2) / float(width) / dt
                    row["motion_flow_mag_mean"] = float(mag.mean())
                    box = person_boxes[i] if person_boxes is not None and i < len(person_boxes) else None
                    if box is not None:
                        sx = width / (w / norm)
                        sy = height / (h / norm)
                        x1, y1, x2, y2 = int(max(0, box[0] * sx)), int(max(0, box[1] * sy)), int(min(width, box[2] * sx)), int(min(height, box[3] * sy))
                        if x2 > x1 and y2 > y1:
                            row["motion_flow_mag_person"] = float(mag[y1:y2, x1:x2].mean())
            self._prev_gray = gray
            self._prev_t = t
            rows.append(row)
        ## END for i, frame in enumerate(batch.frames)...

        return rows


__all__ = ["MotionEnergyExtractor"]
