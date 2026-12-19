"""Ultralytics YOLO COCO object detection: person presence + drink containers + phone."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping

import numpy as np

from phoofflineeeganalysis.behavior_video.extractors.base import FrameFeatureExtractor, register_extractor
from phoofflineeeganalysis.behavior_video.frame_source import FrameBatch, VideoInfo

COCO_TARGET_CLASSES: Dict[int, str] = {0: "person", 39: "bottle", 40: "wine_glass", 41: "cup", 45: "bowl", 67: "cell_phone"}
CONTAINER_CLASSES = ("bottle", "wine_glass", "cup")


@register_extractor
class YoloObjectsExtractor(FrameFeatureExtractor):
    """Columns (coords normalized by ``max(frame_w, frame_h)``):

    - ``person_count``, ``person_conf_max``, ``person_x1/y1/x2/y2`` (largest person), ``person_area_frac``
    - ``obj_<name>_count``, ``obj_<name>_conf_max`` for bottle / wine_glass / cup / bowl / cell_phone
    - ``container{i}_cls/conf/x1/y1/x2/y2`` for the top ``max_containers`` drink containers by confidence

    Shares ``person_box`` (per frame, normalized xyxy or None) with later extractors.
    """

    id = "yolo_objects"
    version = "1"
    requires_backends = ("ultralytics", "torch")
    default_params: Dict[str, Any] = {"weights": "yolo11n.pt", "conf": 0.2, "imgsz": 640, "device": "auto", "max_containers": 4}
    description = "YOLO COCO detection of people, cups/bottles/glasses, bowls and phones."

    def __init__(self) -> None:
        self._model = None
        self._device = "cpu"


    def begin(self, info: VideoInfo, params: Mapping[str, Any]) -> None:
        from phoofflineeeganalysis.behavior_video.model_backends import get_yolo_detector, resolve_device

        self._device = resolve_device(params.get("device", "auto"))
        self._model = get_yolo_detector(str(params.get("weights", "yolo11n.pt")), device=self._device)


    def process_batch(self, batch: FrameBatch, params: Mapping[str, Any]) -> List[Dict[str, Any]]:
        results = self._model.predict(batch.frames, imgsz=int(params.get("imgsz", 640)), conf=float(params.get("conf", 0.2)), classes=list(COCO_TARGET_CLASSES), device=self._device, verbose=False)
        max_containers = int(params.get("max_containers", 4))
        norm = batch.info.norm_scale
        frame_area = float(max(1, batch.info.resized_width * batch.info.resized_height)) / (norm * norm)
        rows: List[Dict[str, Any]] = []
        person_boxes: List[Any] = []
        for res in results:
            boxes = res.boxes
            xyxy = boxes.xyxy.cpu().numpy() / norm if len(boxes) else np.zeros((0, 4))
            confs = boxes.conf.cpu().numpy() if len(boxes) else np.zeros((0,))
            clss = boxes.cls.cpu().numpy().astype(int) if len(boxes) else np.zeros((0,), dtype=int)
            names = np.array([COCO_TARGET_CLASSES.get(int(c), str(int(c))) for c in clss])
            row: Dict[str, Any] = {}
            is_person = names == "person"
            row["person_count"] = int(is_person.sum())
            row["person_conf_max"] = float(confs[is_person].max()) if is_person.any() else 0.0
            if is_person.any():
                pboxes = xyxy[is_person]
                areas = (pboxes[:, 2] - pboxes[:, 0]) * (pboxes[:, 3] - pboxes[:, 1])
                best = pboxes[int(np.argmax(areas))]
                row.update({"person_x1": float(best[0]), "person_y1": float(best[1]), "person_x2": float(best[2]), "person_y2": float(best[3]), "person_area_frac": float(areas.max() / frame_area)})
                person_boxes.append(tuple(float(v) for v in best))
            else:
                row.update({"person_x1": np.nan, "person_y1": np.nan, "person_x2": np.nan, "person_y2": np.nan, "person_area_frac": 0.0})
                person_boxes.append(None)
            for name in COCO_TARGET_CLASSES.values():
                if name == "person":
                    continue
                m = names == name
                row[f"obj_{name}_count"] = int(m.sum())
                row[f"obj_{name}_conf_max"] = float(confs[m].max()) if m.any() else 0.0
            ## END for name in COCO_TARGET_CLASSES.values()...

            cmask = np.isin(names, CONTAINER_CLASSES)
            cidx = np.where(cmask)[0]
            cidx = cidx[np.argsort(-confs[cidx])][:max_containers] if len(cidx) else cidx
            for k in range(max_containers):
                if k < len(cidx):
                    j = int(cidx[k])
                    row.update({f"container{k}_cls": str(names[j]), f"container{k}_conf": float(confs[j]), f"container{k}_x1": float(xyxy[j, 0]), f"container{k}_y1": float(xyxy[j, 1]), f"container{k}_x2": float(xyxy[j, 2]), f"container{k}_y2": float(xyxy[j, 3])})
                else:
                    row.update({f"container{k}_cls": None, f"container{k}_conf": np.nan, f"container{k}_x1": np.nan, f"container{k}_y1": np.nan, f"container{k}_x2": np.nan, f"container{k}_y2": np.nan})
            ## END for k in range(max_containers)...

            rows.append(row)
        ## END for res in results...

        batch.shared["person_box"] = person_boxes
        return rows


__all__ = ["COCO_TARGET_CLASSES", "CONTAINER_CLASSES", "YoloObjectsExtractor"]
