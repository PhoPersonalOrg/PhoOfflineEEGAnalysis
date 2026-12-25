"""Blink masking, interpolation, and moving-median smoothing for pupil traces."""

from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd


def process_pupil_series(pupil: np.ndarray, blink_prob: Optional[np.ndarray] = None, *, blink_thresh: float = 0.5, median_window: int = 7) -> np.ndarray:
    """Notebook postprocess: NaN blink frames, linear interpolate, moving median."""
    series = pd.Series(np.asarray(pupil, dtype=float))
    if blink_prob is not None:
        blink = np.asarray(blink_prob, dtype=float) > float(blink_thresh)
        series = series.mask(blink)
    series = series.interpolate(limit_direction="both")
    window = max(1, int(median_window))
    if window > 1:
        series = series.rolling(window, center=True, min_periods=1).median()
    return series.to_numpy(dtype=float)


__all__ = ["process_pupil_series"]
