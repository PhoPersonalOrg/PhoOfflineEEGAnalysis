"""Built-in eye-video detectors (importing this package registers them)."""

from phoofflineeeganalysis.eye_video.detectors.base import DetectorOutput, EyeDetector, get_detector, order_detectors, register_detector, registered_detector_ids, required_extractors_for, unregister_detector
from phoofflineeeganalysis.eye_video.detectors import blink, eye_open, pupil  # noqa: F401

__all__ = ["DetectorOutput", "EyeDetector", "get_detector", "order_detectors", "register_detector", "registered_detector_ids", "required_extractors_for", "unregister_detector"]
