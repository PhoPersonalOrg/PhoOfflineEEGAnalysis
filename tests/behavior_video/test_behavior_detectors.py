"""Detectors on synthetic feature tables (no models / video needed)."""

import numpy as np
import pandas as pd
import pytest

from phoofflineeeganalysis.behavior_video.aggregate import stitch_features, summarize_day
from phoofflineeeganalysis.behavior_video.detectors import get_detector
from phoofflineeeganalysis.behavior_video.pipeline import BehaviorVideoPipeline
from phoofflineeeganalysis.behavior_video.store import BehaviorStore

FS = 4.0
T0 = 1796673600.0  # conftest.T0_UNIX


def _intervals(out, label=None):
    iv = out.intervals
    return iv if label is None else iv.loc[iv["label"] == label].reset_index(drop=True)


def _run(det_id, features, upstream=None, **params):
    det = get_detector(det_id)
    return det.detect(features, det.merge_params(params), upstream or {})


# ---------------------------------------------------------------- presence

def test_presence_hysteresis_bridges_brief_dropout(make_features):
    t = np.arange(0, 120, 1 / FS)
    person = np.where((t >= 40) & (t < 80), 0.0, 0.9)
    person[(t >= 20) & (t < 21)] = 0.0  # 1 s detector dropout while seated
    out = _run("presence", make_features(t, person_conf_max=person, person_area_frac=0.2))
    present, away = _intervals(out, "present"), _intervals(out, "away")
    assert len(present) == 2
    assert len(away) == 1
    assert away["duration_s"].iloc[0] == pytest.approx(40.0, abs=3.0)
    assert present["duration_s"].sum() == pytest.approx(80.0, abs=3.0)
    assert out.aux["present_mask"].shape == t.shape
    frac = out.timeseries.loc[out.timeseries["series"] == "presence_frac", "value"].to_numpy()
    assert len(frac) == 2 and np.all((frac > 0.2) & (frac < 0.8))


def test_presence_face_only_counts_and_tiny_person_ignored(make_features):
    t = np.arange(0, 30, 1 / FS)
    out = _run("presence", make_features(t, person_conf_max=0.9, person_area_frac=0.001, face_present=np.where(t < 15, 1.0, 0.0)))
    present = _intervals(out, "present")
    assert len(present) == 1 and present["end_unix"].iloc[0] - present["start_unix"].iloc[0] == pytest.approx(15.0, abs=2.0)


def test_presence_does_not_label_coverage_gaps(make_features):
    t = np.concatenate([np.arange(0, 30, 1 / FS), np.arange(90, 120, 1 / FS)])
    out = _run("presence", make_features(t, person_conf_max=0.9, person_area_frac=0.2))
    assert len(_intervals(out, "present")) == 2
    assert len(_intervals(out, "away")) == 0


# ---------------------------------------------------------------- movement

def test_movement_still_vs_active(make_features):
    t = np.arange(0, 300, 1 / FS)
    rng = np.random.default_rng(0)
    sig = np.where(t < 150, 0.01, 0.2) + rng.normal(0, 0.002, len(t))
    out = _run("movement", make_features(t, motion_diff_mean=np.abs(sig)))
    still, active = _intervals(out, "still"), _intervals(out, "active")
    assert len(still) >= 1 and still["end_unix"].max() <= T0 + 160
    assert len(active) >= 1 and active["start_unix"].min() >= T0 + 140
    assert out.aux["signal"] == "motion_diff_mean"
    mm = out.timeseries.loc[out.timeseries["series"] == "motion_mean"]
    assert len(mm) == 30


def test_movement_excludes_away_bins(make_features):
    t = np.arange(0, 200, 1 / FS)
    feats = make_features(t, person_conf_max=np.where(t < 100, 0.9, 0.0), person_area_frac=0.2, motion_diff_mean=0.05)
    presence = _run("presence", feats)
    out = _run("movement", feats, upstream={"presence": presence}, min_duration_s=0.0)
    bins = out.aux["bins"]
    assert (bins.loc[bins["t_center"] > T0 + 110, "label"] == "").all()


# ---------------------------------------------------------------- hand-to-mouth / drinking / medication

def _desk_scene(make_features, gestures, containers=(), duration_s=60.0, pinch_default=0.8):
    """Mouth fixed at (0.5, 0.4) with face_width 0.12 (body scale 0.264); fingertip rests at (0.5, 0.9) except during gestures.

    ``gestures``: ``(t0, t1, tip_y, pinch)``; ``containers``: ``(t0, t1, cls)`` boxes around the mouth.
    """
    t = np.arange(0, duration_s, 1 / FS)
    tip_y = np.full(len(t), 0.9)
    pinch = np.full(len(t), pinch_default)
    for t0, t1, y, p in gestures:
        sel = (t >= t0) & (t < t1)
        tip_y[sel] = y
        pinch[sel] = p
    ## END for t0, t1, y, p in gestures...

    conf = np.zeros(len(t))
    cls = np.array([None] * len(t), dtype=object)
    for t0, t1, c in containers:
        sel = (t >= t0) & (t < t1)
        conf[sel] = 0.8
        cls[sel] = c
    ## END for t0, t1, c in containers...

    return make_features(t, mouth_x=0.5, mouth_y=0.4, face_width=0.12, face_present=1.0, hand0_present=1.0, hand0_tip_x=0.5, hand0_tip_y=tip_y, hand0_cx=0.5, hand0_cy=tip_y, hand0_pinch=pinch,
                         container0_conf=conf, container0_cls=cls, container0_x1=0.42, container0_y1=0.35, container0_x2=0.58, container0_y2=0.55, person_conf_max=0.9, person_area_frac=0.3)


def _pipeline(tmp_path, detectors):
    return BehaviorVideoPipeline(recipe={"enabled_detectors": detectors, "output_root": str(tmp_path)}, store=BehaviorStore(tmp_path))


def test_hand_to_mouth_requires_approach_and_retreat(make_features):
    feats = _desk_scene(make_features, gestures=[(10, 11.5, 0.42, 0.8), (41, 45, 0.56, 0.8), (45, 52, 0.42, 0.8), (52, 56, 0.56, 0.8)])
    out = _run("hand_to_mouth", feats)
    iv = _intervals(out)
    assert len(iv) == 1, "chin-rest without an approach from far must be rejected"
    assert iv["start_unix"].iloc[0] == pytest.approx(T0 + 10, abs=0.5)
    assert iv["duration_s"].iloc[0] == pytest.approx(1.5, abs=0.5)
    assert len(out.aux["candidates"]) == 1 and out.aux["candidates"]["hand_source"].iloc[0].startswith("mp_hand0")
    assert len(_intervals(_run("hand_to_mouth", feats, require_approach=False))) == 2


def test_drinking_and_medication_chain(tmp_path, make_features):
    feats = _desk_scene(make_features, gestures=[(10, 11.5, 0.42, 0.2), (30, 33, 0.42, 0.8)], containers=[(28, 35, "cup")])
    outputs, errors, meta = _pipeline(tmp_path, ["medication_candidate", "drinking"]).run_detectors(feats)
    assert errors == {}
    assert list(meta) == ["hand_to_mouth", "drinking", "medication_candidate"]
    assert len(_intervals(outputs["hand_to_mouth"])) == 2

    drink = _intervals(outputs["drinking"])
    assert len(drink) == 1
    assert drink["start_unix"].iloc[0] == pytest.approx(T0 + 30, abs=0.5)
    assert '"container": "cup"' in drink["meta_json"].iloc[0]

    med = _intervals(outputs["medication_candidate"])
    assert len(med) == 1
    assert med["start_unix"].iloc[0] == pytest.approx(T0 + 10, abs=0.5)
    assert med["confidence"].iloc[0] == pytest.approx(0.85)
    assert '"followed_by_drink_s"' in med["meta_json"].iloc[0]


def test_container_far_from_hand_is_not_drinking(tmp_path, make_features):
    feats = _desk_scene(make_features, gestures=[(30, 33, 0.42, 0.8)])
    feats["container0_conf"] = np.where((feats["t_rel_s"] >= 25) & (feats["t_rel_s"] < 40), 0.8, 0.0)
    feats["container0_cls"] = "bottle"
    feats[["container0_x1", "container0_y1", "container0_x2", "container0_y2"]] = [0.9, 0.9, 0.98, 0.98]
    outputs, errors, _meta = _pipeline(tmp_path, ["drinking"]).run_detectors(feats)
    assert errors == {}
    assert len(_intervals(outputs["drinking"])) == 0
    evaluated = outputs["drinking"].aux["evaluated"]
    assert len(evaluated) == 1 and evaluated["context_frac"].iloc[0] > 0.5 and evaluated["container_frac"].iloc[0] == 0.0


def test_detector_skipped_when_extractor_missing(tmp_path, make_features):
    feats = make_features(np.arange(0, 10, 0.25), extractor_ids=("motion_energy",), motion_diff_mean=0.1)
    outputs, errors, _meta = _pipeline(tmp_path, ["presence", "movement"]).run_detectors(feats)
    assert "presence" in errors and "movement" in outputs


# ---------------------------------------------------------------- cross-clip stitching

def test_stitch_features_drops_overlap_and_presence_spans_clip_boundary(make_features):
    t_a = np.arange(0, 60, 1 / FS)
    t_b = np.arange(58, 120, 1 / FS)
    a = make_features(t_a, video_path=None, person_conf_max=0.9, person_area_frac=0.2)
    b = make_features(t_b, video_path=None, person_conf_max=0.9, person_area_frac=0.2)
    stitched = stitch_features([("b.mkv", b), ("a.mkv", a)])
    assert stitched["t_unix"].is_monotonic_increasing and stitched["t_unix"].is_unique
    assert list(stitched.index) == list(range(len(stitched)))
    assert set(stitched.attrs["extractor_ids"]) >= {"yolo_objects"}
    switch = stitched["video_path"].ne(stitched["video_path"].shift()).cumsum().max()
    assert switch == 2
    assert (stitched.loc[stitched["video_path"] == "b.mkv", "t_unix"] > a["t_unix"].max()).all()

    out = _run("presence", stitched)
    present = _intervals(out, "present")
    assert len(present) == 1, "presence must merge across a contiguous clip boundary"
    assert present["video_path"].iloc[0] == "a.mkv"
    assert present["duration_s"].iloc[0] == pytest.approx(120.0, abs=1.0)


def test_stitch_features_day_bounds_and_empty():
    empty = stitch_features([])
    assert empty.empty and "t_unix" in empty.columns
    df = pd.DataFrame({"t_unix": np.arange(0.0, 10.0)})
    out = stitch_features([("a", df)], start_unix=2.0, end_unix=5.0)
    assert out["t_unix"].tolist() == [2.0, 3.0, 4.0]


def test_summarize_day(make_features):
    t = np.arange(0, 120, 1 / FS)
    out = _run("presence", make_features(t, person_conf_max=np.where(t < 60, 0.9, 0.0), person_area_frac=0.2))
    s = summarize_day(out.intervals, out.timeseries, n_samples=len(t), coverage_s=120.0)
    assert s["label_counts"] == {"away": 1, "present": 1}
    assert s["present_frac"] == pytest.approx(0.5, abs=0.05)
