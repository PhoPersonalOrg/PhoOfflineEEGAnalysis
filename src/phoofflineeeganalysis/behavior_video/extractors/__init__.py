"""Built-in frame feature extractors (importing this package registers them)."""

from phoofflineeeganalysis.behavior_video.extractors.base import FrameFeatureExtractor, get_extractor, order_extractors, register_extractor, registered_extractor_ids, unregister_extractor
from phoofflineeeganalysis.behavior_video.extractors import motion_energy, yolo_objects, yolo_pose, mediapipe_hands_face  # noqa: F401

__all__ = ["FrameFeatureExtractor", "get_extractor", "order_extractors", "register_extractor", "registered_extractor_ids", "unregister_extractor"]
