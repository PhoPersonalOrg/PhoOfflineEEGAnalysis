"""Ultralytics YOLO pose: upper-body COCO keypoints of the most prominent person."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping

import numpy as np

from phoofflineeeganalysis.behavior_video.extractors.base import FrameFeatureExtractor, register_extractor
from phoofflineeeganalysis.behavior_video.frame_source import FrameBatch, VideoInfo

COCO_KEYPOINTS = ["nose", "left_eye", "right_eye", "left_ear", "right_ear", "left_shoulder", "right_shoulder", "left_elbow", "right_elbow", "left_wrist", "right_wrist", "left_hip", "right_hip", "left_knee", "right_knee", "left_ankle", "right_ankle"]
UPPER_BODY_KEYPOINTS = COCO_KEYPOINTS[:11]


@register_extractor
class YoloPoseExtractor(FrameFeatureExtractor):
    """Columns: ``pose_person_conf`` and ``pose_<kp>_x/_y/_c`` for nose, eyes, ears, shoulders, elbows, wrists.

    Coordinates are normalized by ``max(frame_w, frame_h)``; ``_c`` is keypoint confidence (0 when undetected).
    """

    id = "yolo_pose"
    version = "1"
    requires_backends = ("ultralytics", "torch")
    default_params: Dict[str, Any] = {"weights": "yolo11n-pose.pt", "conf": 0.25, "imgsz": 640, "device": "auto"}
    description = "YOLO pose keypoints (nose/eyes/ears/shoulders/elbows/wrists)."

    def __init__(self) -> None:
        self._model = None
        self._device = "cpu"


    def begin(self, info: VideoInfo, params: Mapping[str, Any]) -> None:
        from phoofflineeeganalysis.behavior_video.model_backends import get_yolo_pose, resolve_device

        self._device = resolve_device(params.get("device", "auto"))
        self._model = get_yolo_pose(str(params.get("weights", "yolo11n-pose.pt")), device=self._device)


    def process_batch(self, batch: FrameBatch, params: Mapping[str, Any]) -> List[Dict[str, Any]]:
        results = self._model.predict(batch.frames, imgsz=int(params.get("imgsz", 640)), conf=float(params.get("conf", 0.25)), device=self._device, verbose=False)
        norm = batch.info.norm_scale
        rows: List[Dict[str, Any]] = []
        shared_pose: List[Any] = []
        for res in results:
            row: Dict[str, Any] = {"pose_person_conf": 0.0}
            kps = res.keypoints
            n = 0 if kps is None or kps.xy is None else int(kps.xy.shape[0])
            if n > 0 and len(res.boxes):
                xyxy = res.boxes.xyxy.cpu().numpy()
                areas = (xyxy[:, 2] - xyxy[:, 0]) * (xyxy[:, 3] - xyxy[:, 1])
                best = int(np.argmax(areas))
                xy = kps.xy.cpu().numpy()[best] / norm
                kc = kps.conf.cpu().numpy()[best] if kps.conf is not None else np.ones(xy.shape[0])
                row["pose_person_conf"] = float(res.boxes.conf.cpu().numpy()[best])
                for k, name in enumerate(UPPER_BODY_KEYPOINTS):
                    c = float(kc[k])
                    row[f"pose_{name}_x"] = float(xy[k, 0]) if c > 0 else np.nan
                    row[f"pose_{name}_y"] = float(xy[k, 1]) if c > 0 else np.nan
                    row[f"pose_{name}_c"] = c
                ## END for k, name in enumerate(UPPER_BODY_KEYPOINTS)...

                shared_pose.append({name: (row[f"pose_{name}_x"], row[f"pose_{name}_y"], row[f"pose_{name}_c"]) for name in UPPER_BODY_KEYPOINTS})
            else:
                for name in UPPER_BODY_KEYPOINTS:
                    row[f"pose_{name}_x"] = np.nan
                    row[f"pose_{name}_y"] = np.nan
                    row[f"pose_{name}_c"] = 0.0
                ## END for name in UPPER_BODY_KEYPOINTS...

                shared_pose.append(None)
            rows.append(row)
        ## END for res in results...

        batch.shared["pose"] = shared_pose
        return rows


__all__ = ["COCO_KEYPOINTS", "UPPER_BODY_KEYPOINTS", "YoloPoseExtractor"]
