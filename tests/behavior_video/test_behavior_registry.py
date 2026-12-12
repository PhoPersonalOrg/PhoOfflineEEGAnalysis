"""Registry extensibility: new detectors/extractors are discovered with no other code changes."""

import sys
import textwrap

import numpy as np
import pytest

from phoofflineeeganalysis.behavior_video.detectors.base import BehaviorDetector, DetectorOutput, order_detectors, register_detector, registered_detector_ids, required_extractors_for, unregister_detector
from phoofflineeeganalysis.behavior_video.extractors.base import order_extractors, registered_extractor_ids
from phoofflineeeganalysis.behavior_video.intervals import col, make_intervals_df, mask_to_intervals
from phoofflineeeganalysis.behavior_video.pipeline import BehaviorVideoPipeline
from phoofflineeeganalysis.behavior_video.recipe import effective_extractor_ids, normalize_behavior_recipe
from phoofflineeeganalysis.behavior_video.store import BehaviorStore


def test_builtins_registered():
    assert {"presence", "movement", "hand_to_mouth", "drinking", "medication_candidate"} <= set(registered_detector_ids())
    assert {"yolo_objects", "yolo_pose", "mediapipe_hands_face", "motion_energy"} <= set(registered_extractor_ids())


def test_order_detectors_expands_required_and_orders_optional():
    assert order_detectors(["medication_candidate"]) == ["hand_to_mouth", "medication_candidate"]
    order = order_detectors(["medication_candidate", "drinking", "movement", "presence"])
    assert order.index("hand_to_mouth") < order.index("drinking") < order.index("medication_candidate")
    assert order.index("presence") < order.index("movement")
    assert set(required_extractors_for(["drinking"])) == {"yolo_objects", "yolo_pose"}


def test_extractor_order_respects_person_mask_dependency():
    assert order_extractors(["motion_energy", "yolo_objects"]) == ["yolo_objects", "motion_energy"]
    recipe = normalize_behavior_recipe({"enabled_extractors": ["motion_energy"], "enabled_detectors": ["movement"], "params_by_extractor": {"motion_energy": {"use_person_mask": False}}})
    assert effective_extractor_ids(recipe) == ["motion_energy"]


def test_dummy_detector_is_discovered_and_run(tmp_path, make_features):
    @register_detector
    class _PhoneUseTestDetector(BehaviorDetector):
        id = "phone_use_test"
        requires_extractors = ("yolo_objects",)
        optional_detectors = ("presence",)
        default_params = {"conf": 0.4, "min_duration_s": 2.0}

        def detect(self, features, params, upstream):
            t = features["t_unix"].to_numpy()
            mask = col(features, "obj_cell_phone_conf_max", 0.0) >= params["conf"]
            spans = mask_to_intervals(t, mask, min_duration_s=params["min_duration_s"])
            assert "presence" in upstream
            return DetectorOutput(intervals=make_intervals_df([{"start_unix": s, "end_unix": e, "label": "phone_use"} for s, e, _, _ in spans], self.id))

    try:
        assert "phone_use_test" in registered_detector_ids()
        t = np.arange(0, 30, 0.25)
        feats = make_features(t, person_conf_max=0.9, person_area_frac=0.2, obj_cell_phone_conf_max=np.where((t > 10) & (t < 20), 0.8, 0.0))
        pipe = BehaviorVideoPipeline(recipe={"enabled_detectors": ["phone_use_test", "presence"]}, store=BehaviorStore(tmp_path))
        outputs, errors, meta = pipe.run_detectors(feats)
        assert errors == {}
        assert list(meta) == ["presence", "phone_use_test"]
        iv = outputs["phone_use_test"].intervals
        assert len(iv) == 1 and iv["label"].iloc[0] == "phone_use" and iv["duration_s"].iloc[0] == pytest.approx(10.0, abs=0.5)
    finally:
        unregister_detector("phone_use_test")
    assert "phone_use_test" not in registered_detector_ids()


def test_plugin_module_registers_via_recipe(tmp_path, monkeypatch):
    (tmp_path / "bv_test_plugin_mod.py").write_text(textwrap.dedent("""
        from phoofflineeeganalysis.behavior_video.detectors.base import BehaviorDetector, DetectorOutput, register_detector

        @register_detector
        class PluginDetector(BehaviorDetector):
            id = "plugin_test_detector"

            def detect(self, features, params, upstream):
                return DetectorOutput()
    """))
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        BehaviorVideoPipeline(recipe={"plugin_modules": ["bv_test_plugin_mod"], "enabled_detectors": ["plugin_test_detector"]}, store=BehaviorStore(tmp_path / "out"))
        assert "plugin_test_detector" in registered_detector_ids()
    finally:
        unregister_detector("plugin_test_detector")
        sys.modules.pop("bv_test_plugin_mod", None)


def test_detector_params_digest_changes_with_params():
    from phoofflineeeganalysis.behavior_video.detectors import get_detector

    det = get_detector("presence")
    assert det.params_digest(det.merge_params()) != det.params_digest(det.merge_params({"on_threshold": 0.6}))
