"""Built-in interaction detectors (importing this package registers them)."""

from phoofflineeeganalysis.interaction_events.detectors.base import DetectorOutput, InteractionDetector, get_detector, order_detectors, register_detector, registered_detector_ids, unregister_detector
from phoofflineeeganalysis.interaction_events.detectors import app_focus, switch_rate, ui_actions, window_lifecycle  # noqa: F401

__all__ = ["DetectorOutput", "InteractionDetector", "get_detector", "order_detectors", "register_detector", "registered_detector_ids", "unregister_detector"]
