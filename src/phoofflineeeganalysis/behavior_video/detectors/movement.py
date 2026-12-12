"""How much the user moves per unit time: binned motion energy + still / active / fidgeting intervals."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

import numpy as np
import pandas as pd

from phoofflineeeganalysis.behavior_video.detectors.base import BehaviorDetector, DetectorOutput, register_detector
from phoofflineeeganalysis.behavior_video.intervals import bin_times, col, make_intervals_df, make_timeseries_df, mask_to_intervals, video_path_at


@register_detector
class MovementDetector(BehaviorDetector):
    """Per ``bin_s`` bin: mean/std of the first available signal in ``signal_columns``.

    Bins where the user is away (from ``presence``) are excluded. Thresholds default to day-relative
    quantiles of present bins (``still_quantile`` / ``active_quantile``) unless absolute
    ``still_threshold`` / ``active_threshold`` are given. ``fidgeting`` = non-active bins whose
    within-bin coefficient of variation >= ``fidget_cv``.
    """

    id = "movement"
    version = "1"
    requires_extractors = ("motion_energy",)
    optional_detectors = ("presence",)
    labels = ("still", "active", "fidgeting")
    default_params: Dict[str, Any] = {"signal_columns": ["motion_flow_mag_person", "motion_flow_mag_mean", "motion_diff_mean"], "bin_s": 10.0, "still_quantile": 0.25, "active_quantile": 0.8, "still_threshold": None, "active_threshold": None, "fidget_cv": 1.5, "min_present_frac": 0.5, "min_duration_s": 20.0, "emit_labels": ["still", "active", "fidgeting"]}
    description = "Binned movement level (motion energy per unit time) and still/active/fidgeting intervals."

    def detect(self, features: pd.DataFrame, params: Mapping[str, Any], upstream: Mapping[str, DetectorOutput]) -> DetectorOutput:
        t = features["t_unix"].to_numpy(dtype=float)
        signal_name: Optional[str] = None
        for name in params["signal_columns"]:
            if name in features.columns and np.isfinite(col(features, name)).any():
                signal_name = name
                break
        ## END for name in params["signal_columns"]...

        if signal_name is None:
            return DetectorOutput()
        sig = col(features, signal_name)
        present = upstream["presence"].aux.get("present_mask") if "presence" in upstream else None
        present = np.asarray(present, dtype=float) if present is not None and len(present) == len(t) else np.ones(len(t))
        bin_s = float(params["bin_s"])
        bins = bin_times(t, bin_s, origin=0.0)
        df = pd.DataFrame({"bin": bins, "sig": sig, "present": present})
        g = df.groupby("bin")
        agg = pd.DataFrame({"mean": g["sig"].mean(), "std": g["sig"].std(), "n": g["sig"].count(), "present": g["present"].mean()})
        agg["t_center"] = (agg.index.to_numpy() + 0.5) * bin_s
        agg["cv"] = agg["std"] / agg["mean"].replace(0.0, np.nan)
        usable = (agg["present"] >= float(params["min_present_frac"])) & (agg["n"] > 0) & np.isfinite(agg["mean"])
        ref = agg.loc[usable, "mean"]
        still_thr = params.get("still_threshold")
        active_thr = params.get("active_threshold")
        still_thr = float(still_thr) if still_thr is not None else (float(ref.quantile(float(params["still_quantile"]))) if len(ref) else np.nan)
        active_thr = float(active_thr) if active_thr is not None else (float(ref.quantile(float(params["active_quantile"]))) if len(ref) else np.nan)
        label = np.full(len(agg), "", dtype=object)
        m = agg["mean"].to_numpy()
        cv = agg["cv"].to_numpy()
        u = usable.to_numpy()
        label[u & (m <= still_thr)] = "still"
        label[u & (m >= active_thr)] = "active"
        fidget = u & (m > still_thr) & (m < active_thr) & (np.nan_to_num(cv, nan=0.0) >= float(params["fidget_cv"]))
        label[fidget] = "fidgeting"
        label[u & (label == "")] = "moderate"
        tc = agg["t_center"].to_numpy()
        records: List[Dict[str, Any]] = []
        for lab in params["emit_labels"]:
            for start, end, i0, i1 in mask_to_intervals(tc, label == lab, max_gap_s=1.5 * bin_s, min_duration_s=float(params["min_duration_s"])):
                records.append({"start_unix": start, "end_unix": end, "label": lab, "confidence": None, "video_path": video_path_at(features, start), "meta": {"mean_motion": float(np.nanmean(m[i0:i1 + 1])), "signal": signal_name, "still_threshold": still_thr, "active_threshold": active_thr}})
            ## END for start, end, i0, i1 in mask_to_intervals(...)...

        ## END for lab in params["emit_labels"]...

        timeseries = make_timeseries_df(tc, {"motion_mean": m, "motion_std": agg["std"].to_numpy(), "motion_present_frac": agg["present"].to_numpy()}, self.id)
        return DetectorOutput(intervals=make_intervals_df(records, self.id), timeseries=timeseries, aux={"bins": agg.assign(label=label), "signal": signal_name, "still_threshold": still_thr, "active_threshold": active_thr})


__all__ = ["MovementDetector"]
