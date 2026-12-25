"""Drinking: a hand-to-mouth gesture while a cup / bottle / glass is held near the hand or mouth (+ head tilt)."""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Mapping, Optional, Tuple

import numpy as np
import pandas as pd

from phoofflineeeganalysis.behavior_video.detectors.base import BehaviorDetector, DetectorOutput, register_detector
from phoofflineeeganalysis.behavior_video.intervals import col, make_intervals_df, video_path_at


def point_box_distance(px: np.ndarray, py: np.ndarray, x1: np.ndarray, y1: np.ndarray, x2: np.ndarray, y2: np.ndarray) -> np.ndarray:
    """Euclidean distance from points to axis-aligned boxes (0 inside); NaN where any input is NaN."""
    dx = np.maximum.reduce([x1 - px, np.zeros_like(px), px - x2])
    dy = np.maximum.reduce([y1 - py, np.zeros_like(py), py - y2])
    return np.hypot(dx, dy)


def container_proximity(features: pd.DataFrame, hand_x: np.ndarray, hand_y: np.ndarray, mouth_x: np.ndarray, mouth_y: np.ndarray, scale: np.ndarray, conf_min: float, margin: float) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per-sample: (container near hand-or-mouth, any container visible, nearest container class)."""
    n = len(features)
    near = np.zeros(n, dtype=bool)
    visible = np.zeros(n, dtype=bool)
    best_d = np.full(n, np.inf)
    best_cls = np.array([None] * n, dtype=object)
    k = 0
    while f"container{k}_conf" in features.columns:
        conf = np.nan_to_num(col(features, f"container{k}_conf", 0.0), nan=0.0)
        ok = conf >= conf_min
        x1, y1, x2, y2 = (col(features, f"container{k}_{c}") for c in ("x1", "y1", "x2", "y2"))
        d_hand = point_box_distance(hand_x, hand_y, x1, y1, x2, y2) / scale
        d_mouth = point_box_distance(mouth_x, mouth_y, x1, y1, x2, y2) / scale
        d = np.fmin(d_hand, d_mouth)
        d = np.where(ok & np.isfinite(d), d, np.inf)
        visible |= ok
        near |= d <= margin
        better = d < best_d
        best_d = np.where(better, d, best_d)
        cls_vals = features[f"container{k}_cls"].to_numpy(dtype=object) if f"container{k}_cls" in features.columns else np.array([None] * n, dtype=object)
        best_cls = np.where(better, cls_vals, best_cls)
        k += 1
    ## END while f"container{k}_conf" in features.columns...

    return near, visible, best_cls


@register_detector
class DrinkingDetector(BehaviorDetector):
    """Label ``drinking`` (meta ``container`` = cup / bottle / wine_glass).

    Evaluates each ``hand_to_mouth`` gesture (padded by ``pad_s``):
    - ``container_frac``: fraction of samples with a container box within ``margin`` body-scale units of the hand or mouth
    - ``context_frac``: fraction of samples in +/- ``context_s`` with any container visible
    - ``tilt_score``: head pitch change vs. the preceding baseline, scaled by ``tilt_deg``
    ``aux['evaluated']`` keeps every evaluated gesture (used by ``medication_candidate``).
    """

    id = "drinking"
    version = "1"
    requires_extractors = ("yolo_objects",)
    requires_detectors = ("hand_to_mouth",)
    labels = ("drinking",)
    default_params: Dict[str, Any] = {"pad_s": 1.0, "context_s": 5.0, "container_conf_min": 0.25, "margin": 0.35, "min_container_frac": 0.25, "min_context_frac": 0.5, "min_tilt_score": 0.5, "tilt_deg": 12.0, "baseline_s": 10.0, "min_confidence": 0.35}
    description = "Drinking from a cup/bottle/glass (hand-to-mouth + container + head tilt)."

    def detect(self, features: pd.DataFrame, params: Mapping[str, Any], upstream: Mapping[str, DetectorOutput]) -> DetectorOutput:
        h2m = upstream["hand_to_mouth"]
        cands: pd.DataFrame = h2m.aux.get("candidates", pd.DataFrame())
        samples: Optional[pd.DataFrame] = h2m.aux.get("samples")
        if cands is None or cands.empty or samples is None:
            return DetectorOutput(aux={"evaluated": pd.DataFrame()})
        t = features["t_unix"].to_numpy(dtype=float)
        near, visible, best_cls = container_proximity(features, samples["hand_x"].to_numpy(dtype=float), samples["hand_y"].to_numpy(dtype=float), samples["mouth_x"].to_numpy(dtype=float), samples["mouth_y"].to_numpy(dtype=float), samples["scale"].to_numpy(dtype=float), float(params["container_conf_min"]), float(params["margin"]))
        pitch = col(features, "head_pitch_deg")
        pad, ctx, base_s = float(params["pad_s"]), float(params["context_s"]), float(params["baseline_s"])
        records: List[Dict[str, Any]] = []
        evaluated: List[Dict[str, Any]] = []
        for cand in cands.itertuples(index=False):
            start, end = float(cand.start_unix), float(cand.end_unix)
            win = (t >= start - pad) & (t <= end + pad)
            ctx_win = (t >= start - ctx) & (t <= end + ctx)
            container_frac = float(near[win].mean()) if win.any() else 0.0
            context_frac = float(visible[ctx_win].mean()) if ctx_win.any() else 0.0
            base = (t >= start - base_s) & (t < start - pad)
            tilt_score = 0.0
            if np.isfinite(pitch[win]).any() and np.isfinite(pitch[base]).any():
                delta = float(np.nanmax(np.abs(pitch[win] - np.nanmedian(pitch[base]))))
                tilt_score = float(np.clip(delta / float(params["tilt_deg"]), 0.0, 1.0))
            classes = [c for c in best_cls[win & near] if c]
            container = Counter(classes).most_common(1)[0][0] if classes else None
            conf = float(np.clip(0.6 * min(1.0, container_frac / 0.5) + 0.2 * tilt_score + 0.2 * min(1.0, context_frac / 0.5), 0.0, 1.0))
            is_drinking = (container_frac >= float(params["min_container_frac"]) or (context_frac >= float(params["min_context_frac"]) and tilt_score >= float(params["min_tilt_score"]))) and conf >= float(params["min_confidence"])
            row = {"start_unix": start, "end_unix": end, "i0": int(cand.i0), "i1": int(cand.i1), "container_frac": container_frac, "context_frac": context_frac, "tilt_score": tilt_score, "container": container, "drinking_confidence": conf, "is_drinking": bool(is_drinking), "min_pinch": cand.min_pinch, "hand_source": cand.hand_source, "min_dist": cand.min_dist}
            evaluated.append(row)
            if is_drinking:
                records.append({"start_unix": start, "end_unix": end, "label": "drinking", "confidence": conf, "video_path": video_path_at(features, start), "meta": {k: row[k] for k in ("container", "container_frac", "context_frac", "tilt_score", "hand_source")}})
        ## END for cand in cands.itertuples(index=False)...

        return DetectorOutput(intervals=make_intervals_df(records, self.id), aux={"evaluated": pd.DataFrame(evaluated)})


__all__ = ["point_box_distance", "container_proximity", "DrinkingDetector"]
