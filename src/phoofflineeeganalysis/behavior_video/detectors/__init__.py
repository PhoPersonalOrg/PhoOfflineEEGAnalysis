"""Built-in behavior detectors (importing this package registers them)."""

from phoofflineeeganalysis.behavior_video.detectors.base import BehaviorDetector, DetectorOutput, get_detector, order_detectors, register_detector, registered_detector_ids, required_extractors_for, unregister_detector
from phoofflineeeganalysis.behavior_video.detectors import presence, movement, hand_to_mouth, drinking, medication  # noqa: F401

__all__ = ["BehaviorDetector", "DetectorOutput", "get_detector", "order_detectors", "register_detector", "registered_detector_ids", "required_extractors_for", "unregister_detector"]
