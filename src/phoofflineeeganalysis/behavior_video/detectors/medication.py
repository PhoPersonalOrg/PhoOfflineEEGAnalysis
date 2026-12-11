"""Medication-taking candidates: short container-free hand-to-mouth gestures (pinch grip), often followed by a drink.

COCO has no pill class, so these are low-confidence *candidates* meant for review (or for fusing with
dose logs), not ground truth.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping

import numpy as np
import pandas as pd

from phoofflineeeganalysis.behavior_video.detectors.base import BehaviorDetector, DetectorOutput, register_detector
from phoofflineeeganalysis.behavior_video.intervals import col, make_intervals_df, video_path_at


@register_detector
class MedicationCandidateDetector(BehaviorDetector):
    """Label ``medication_candidate``. Confidence =
    ``base + w_pinch * pinch + w_follow * followed_by_drink + w_mouth * mouth_opened``,
    halved when more than ``max_burst`` gestures occur within ``burst_window_s`` (eating, nail biting, ...).
    """

    id = "medication_candidate"
    version = "1"
    requires_extractors = ("yolo_pose",)
    requires_detectors = ("hand_to_mouth",)
    optional_detectors = ("drinking",)
    labels = ("medication_candidate",)
    default_params: Dict[str, Any] = {"max_container_frac": 0.1, "max_duration_s": 5.0, "pinch_threshold": 0.35, "follow_window_s": 120.0, "mouth_open_threshold": 0.05, "base": 0.2, "w_pinch": 0.3, "w_follow": 0.35, "w_mouth": 0.15, "burst_window_s": 60.0, "max_burst": 3, "min_confidence": 0.35}
    description = "Candidate medication-taking gestures (pinch-to-mouth, then drink)."

    def detect(self, features: pd.DataFrame, params: Mapping[str, Any], upstream: Mapping[str, DetectorOutput]) -> DetectorOutput:
        evaluated = upstream["drinking"].aux.get("evaluated") if "drinking" in upstream else None
        if evaluated is None or evaluated.empty:
            evaluated = upstream["hand_to_mouth"].aux.get("candidates", pd.DataFrame()).copy()
            if not evaluated.empty:
                evaluated["container_frac"] = 0.0
                evaluated["is_drinking"] = False
        if evaluated is None or evaluated.empty:
            return DetectorOutput()
        drink_starts = evaluated.loc[evaluated["is_drinking"].astype(bool), "start_unix"].to_numpy(dtype=float)
        all_starts = evaluated["start_unix"].to_numpy(dtype=float)
        t = features["t_unix"].to_numpy(dtype=float)
        mouth_open = col(features, "mouth_open")
        records: List[Dict[str, Any]] = []
        for row in evaluated.itertuples(index=False):
            start, end = float(row.start_unix), float(row.end_unix)
            if bool(row.is_drinking) or float(row.container_frac) > float(params["max_container_frac"]) or (end - start) > float(params["max_duration_s"]):
                continue
            pinch = float(row.min_pinch) if row.min_pinch is not None and np.isfinite(row.min_pinch) else np.nan
            pinch_score = 1.0 if (np.isfinite(pinch) and pinch <= float(params["pinch_threshold"])) else 0.0
            follow_s = drink_starts[(drink_starts > end) & (drink_starts <= end + float(params["follow_window_s"]))]
            followed = 1.0 if follow_s.size else 0.0
            win = (t >= start) & (t <= end)
            mo = float(np.nanmax(mouth_open[win])) if np.isfinite(mouth_open[win]).any() else np.nan
            mouth_score = 1.0 if (np.isfinite(mo) and mo >= float(params["mouth_open_threshold"])) else 0.0
            conf = float(params["base"]) + float(params["w_pinch"]) * pinch_score + float(params["w_follow"]) * followed + float(params["w_mouth"]) * mouth_score
            n_burst = int(((all_starts >= start - float(params["burst_window_s"]) / 2) & (all_starts <= start + float(params["burst_window_s"]) / 2)).sum())
            if n_burst > int(params["max_burst"]):
                conf *= 0.5
            conf = float(np.clip(conf, 0.0, 1.0))
            if conf < float(params["min_confidence"]):
                continue
            meta = {"min_pinch": pinch, "pinch_grip": bool(pinch_score), "followed_by_drink_s": float(follow_s.min() - end) if follow_s.size else None, "mouth_open_max": mo, "burst_count": n_burst, "hand_source": row.hand_source}
            records.append({"start_unix": start, "end_unix": end, "label": "medication_candidate", "confidence": conf, "video_path": video_path_at(features, start), "meta": meta})
        ## END for row in evaluated.itertuples(index=False)...

        return DetectorOutput(intervals=make_intervals_df(records, self.id))


__all__ = ["MedicationCandidateDetector"]
