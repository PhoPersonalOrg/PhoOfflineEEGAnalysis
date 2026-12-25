"""MediaPipe Tasks hand + face landmarks: hand positions, pinch grip, mouth center, head pitch."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional

import numpy as np

from phoofflineeeganalysis.behavior_video.extractors.base import FrameFeatureExtractor, register_extractor
from phoofflineeeganalysis.behavior_video.frame_source import FrameBatch, VideoInfo

MOUTH_LANDMARKS = (13, 14, 78, 308)
FACE_WIDTH_LANDMARKS = (234, 454)
THUMB_TIP, INDEX_TIP, WRIST, MIDDLE_MCP = 4, 8, 0, 9


def _empty_row(max_hands: int) -> Dict[str, Any]:
    row: Dict[str, Any] = {"mp_ran": False, "face_present": False, "mouth_x": np.nan, "mouth_y": np.nan, "face_width": np.nan, "face_cx": np.nan, "face_cy": np.nan, "head_pitch_deg": np.nan, "head_yaw_deg": np.nan, "mouth_open": np.nan, "hands_count": 0}
    for i in range(max_hands):
        row.update({f"hand{i}_present": False, f"hand{i}_is_right": np.nan, f"hand{i}_score": np.nan, f"hand{i}_cx": np.nan, f"hand{i}_cy": np.nan, f"hand{i}_tip_x": np.nan, f"hand{i}_tip_y": np.nan, f"hand{i}_pinch": np.nan, f"hand{i}_size": np.nan})
    ## END for i in range(max_hands)...

    return row


@register_extractor
class MediaPipeHandsFaceExtractor(FrameFeatureExtractor):
    """Columns (coords normalized by ``max(frame_w, frame_h)``):

    - ``face_present``, ``mouth_x/y``, ``face_width``, ``face_cx/cy``, ``head_pitch_deg``, ``head_yaw_deg``, ``mouth_open``
    - ``hand{i}_present/is_right/score/cx/cy/tip_x/tip_y/pinch/size`` (``tip`` = thumb/index tip midpoint,
      ``pinch`` = thumb-index tip distance / hand size; small values mean a precision grip, e.g. holding a pill)
    - ``mp_ran``: False when skipped (no person detected and ``run_only_when_person_present``)
    """

    id = "mediapipe_hands_face"
    version = "1"
    requires_backends = ("mediapipe",)
    run_after = ("yolo_objects", "yolo_pose")
    default_params: Dict[str, Any] = {"max_hands": 2, "min_detection_confidence": 0.4, "min_tracking_confidence": 0.4, "run_only_when_person_present": True}
    description = "MediaPipe hand landmarks (pinch grip) and face landmarks (mouth, head pose)."

    def __init__(self) -> None:
        self._hands = None
        self._face = None
        self._last_ts_ms = -1


    def begin(self, info: VideoInfo, params: Mapping[str, Any]) -> None:
        from phoofflineeeganalysis.behavior_video.model_backends import get_mediapipe_face, get_mediapipe_hands

        self._hands = get_mediapipe_hands(num_hands=int(params.get("max_hands", 2)), min_detection_confidence=float(params.get("min_detection_confidence", 0.4)), min_tracking_confidence=float(params.get("min_tracking_confidence", 0.4)))
        self._face = get_mediapipe_face(num_faces=1, min_detection_confidence=float(params.get("min_detection_confidence", 0.4)))
        self._last_ts_ms = -1


    def end(self) -> None:
        for obj in (self._hands, self._face):
            if obj is not None:
                try:
                    obj.close()
                except Exception:
                    pass
        ## END for obj in (self._hands, self._face)...

        self._hands = None
        self._face = None


    @classmethod
    def _pitch_yaw_from_matrix(cls, matrix: Any) -> tuple:
        m = np.asarray(matrix, dtype=float).reshape(4, 4)
        r = m[:3, :3]
        pitch = math.degrees(math.atan2(-r[1, 2], r[2, 2]))
        yaw = math.degrees(math.asin(max(-1.0, min(1.0, r[0, 2]))))
        return pitch, yaw


    def process_batch(self, batch: FrameBatch, params: Mapping[str, Any]) -> List[Dict[str, Any]]:
        import cv2
        import mediapipe as mp

        max_hands = int(params.get("max_hands", 2))
        only_present = bool(params.get("run_only_when_person_present", True))
        person_boxes = batch.shared.get("person_box")
        poses = batch.shared.get("pose")
        info = batch.info
        norm = info.norm_scale
        rows: List[Dict[str, Any]] = []
        for i, frame in enumerate(batch.frames):
            row = _empty_row(max_hands)
            has_person_info = person_boxes is not None or poses is not None
            person_here = (person_boxes is not None and person_boxes[i] is not None) or (poses is not None and poses[i] is not None)
            if only_present and has_person_info and not person_here:
                rows.append(row)
                continue
            ts_ms = int(round(float(batch.t_rel_s[i]) * 1000.0))
            if ts_ms <= self._last_ts_ms:
                ts_ms = self._last_ts_ms + 1
            self._last_ts_ms = ts_ms
            h, w = frame.shape[:2]
            sx, sy = w / norm, h / norm
            image = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)))
            row["mp_ran"] = True
            face_res = self._face.detect_for_video(image, ts_ms)
            if face_res.face_landmarks:
                lms = face_res.face_landmarks[0]
                pts = np.array([[lm.x * sx, lm.y * sy] for lm in lms])
                mouth = pts[list(MOUTH_LANDMARKS)].mean(axis=0)
                fw = float(np.linalg.norm(pts[FACE_WIDTH_LANDMARKS[0]] - pts[FACE_WIDTH_LANDMARKS[1]]))
                row.update({"face_present": True, "mouth_x": float(mouth[0]), "mouth_y": float(mouth[1]), "face_width": fw, "face_cx": float(pts[:, 0].mean()), "face_cy": float(pts[:, 1].mean()), "mouth_open": float(np.linalg.norm(pts[13] - pts[14]) / max(fw, 1e-6))})
                if getattr(face_res, "facial_transformation_matrixes", None):
                    pitch, yaw = self._pitch_yaw_from_matrix(face_res.facial_transformation_matrixes[0])
                    row["head_pitch_deg"] = pitch
                    row["head_yaw_deg"] = yaw
            hand_res = self._hands.detect_for_video(image, ts_ms)
            n_hands = min(max_hands, len(hand_res.hand_landmarks or []))
            row["hands_count"] = n_hands
            for k in range(n_hands):
                lms = hand_res.hand_landmarks[k]
                pts = np.array([[lm.x * sx, lm.y * sy] for lm in lms])
                size = float(np.linalg.norm(pts[WRIST] - pts[MIDDLE_MCP]))
                tip = (pts[THUMB_TIP] + pts[INDEX_TIP]) / 2.0
                handed: Optional[Any] = hand_res.handedness[k][0] if hand_res.handedness and hand_res.handedness[k] else None
                row.update({f"hand{k}_present": True, f"hand{k}_is_right": float(handed.category_name.lower() == "right") if handed is not None else np.nan, f"hand{k}_score": float(handed.score) if handed is not None else np.nan, f"hand{k}_cx": float(pts[:, 0].mean()), f"hand{k}_cy": float(pts[:, 1].mean()), f"hand{k}_tip_x": float(tip[0]), f"hand{k}_tip_y": float(tip[1]), f"hand{k}_pinch": float(np.linalg.norm(pts[THUMB_TIP] - pts[INDEX_TIP]) / max(size, 1e-6)), f"hand{k}_size": size})
            ## END for k in range(n_hands)...

            rows.append(row)
        ## END for i, frame in enumerate(batch.frames)...

        return rows


__all__ = ["MediaPipeHandsFaceExtractor"]
