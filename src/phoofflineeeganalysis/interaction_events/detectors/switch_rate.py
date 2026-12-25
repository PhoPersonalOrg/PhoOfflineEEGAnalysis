"""Focus-switches-per-minute timeseries and rapid-switching intervals."""

from __future__ import annotations

from typing import Any, List, Mapping

import numpy as np
import pandas as pd

from phoofflineeeganalysis.interaction_events.detectors.base import DetectorOutput, InteractionDetector, register_detector
from phoofflineeeganalysis.interaction_events.intervals import make_intervals_df, make_timeseries_df


@register_detector
class SwitchRateDetector(InteractionDetector):
    id = "switch_rate"
    version = "1"
    description = "Focus switches per minute, plus rapid_switching intervals above a threshold."
    default_params = {"bin_s": 60.0, "switches_per_min": 8.0, "min_bins": 1}


    def detect(self, events: pd.DataFrame, params: Mapping[str, Any], upstream: Mapping[str, DetectorOutput]) -> DetectorOutput:
        if events is None or events.empty:
            return DetectorOutput()
        focus = events.loc[events["event_type"].astype(str) == "focus_changed", "wall_clock_unix"].dropna().astype(float).sort_values()
        if focus.empty:
            return DetectorOutput()
        bin_s = max(1.0, float(params.get("bin_s", 60.0)))
        threshold = float(params.get("switches_per_min", 8.0))
        t0 = float(focus.iloc[0])
        t1 = float(focus.iloc[-1])
        if t1 <= t0:
            t1 = t0 + bin_s
        edges = np.arange(t0, t1 + bin_s, bin_s)
        if edges.size < 2:
            edges = np.array([t0, t0 + bin_s])
        counts, _ = np.histogram(focus.to_numpy(), bins=edges)
        rate = counts.astype(float) * (60.0 / bin_s)
        centers = (edges[:-1] + edges[1:]) / 2.0
        timeseries = make_timeseries_df(centers, {"focus_switches_per_min": rate}, self.id)
        hot = rate >= threshold
        records: List[dict] = []
        i = 0
        min_bins = max(1, int(params.get("min_bins", 1)))
        while i < hot.size:
            if not hot[i]:
                i += 1
                continue
            j = i
            while j < hot.size and hot[j]:
                j += 1
            if (j - i) >= min_bins:
                records.append({
                    "start_unix": float(edges[i]),
                    "end_unix": float(edges[j]),
                    "label": "rapid_switching",
                    "confidence": float(np.max(rate[i:j])),
                    "meta": {"peak_per_min": float(np.max(rate[i:j])), "threshold": threshold},
                })
            i = j
        ## END while i < hot.size...

        return DetectorOutput(intervals=make_intervals_df(records, self.id), timeseries=timeseries)
