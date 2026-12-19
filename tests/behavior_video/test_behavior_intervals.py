"""Interval helpers and the standard interval/timeseries schema."""

import json

import numpy as np
import pytest

from phoofflineeeganalysis.behavior_video.intervals import INTERVAL_COLUMNS, TIMESERIES_COLUMNS, hysteresis, make_intervals_df, make_timeseries_df, mask_to_intervals


def test_mask_to_intervals_merges_short_gaps_and_drops_short_runs():
    t = np.arange(0, 20, 0.25)
    mask = (t < 5) | ((t >= 5.5) & (t < 10)) | ((t >= 15) & (t < 15.5))
    spans = mask_to_intervals(t, mask, merge_gap_s=1.0, min_duration_s=1.0)
    assert len(spans) == 1
    start, end, i0, i1 = spans[0]
    assert start == pytest.approx(-0.125) and end == pytest.approx(9.875)
    assert (i0, i1) == (0, int(np.flatnonzero(t < 10)[-1]))


def test_mask_to_intervals_never_merges_across_coverage_gap():
    t = np.concatenate([np.arange(0, 10, 0.25), np.arange(30, 40, 0.25)])
    spans = mask_to_intervals(t, np.ones(len(t), dtype=bool), max_gap_s=5.0, merge_gap_s=60.0)
    assert len(spans) == 2
    assert spans[0][1] < 10.5 and spans[1][0] > 29.5


def test_mask_to_intervals_max_duration():
    t = np.arange(0, 30, 0.5)
    assert mask_to_intervals(t, t < 20, max_duration_s=10.0) == []


def test_hysteresis_holds_between_thresholds_and_through_nan():
    s = np.array([0.0, 0.6, 0.4, np.nan, 0.35, 0.2, 0.45, 0.55])
    np.testing.assert_array_equal(hysteresis(s, 0.5, 0.3), [False, True, True, True, True, False, False, True])


def test_make_intervals_df_schema_and_nan_meta_is_valid_json():
    df = make_intervals_df([{"start_unix": 100.0, "end_unix": 103.5, "label": "drinking", "confidence": 0.7, "video_path": "a.mkv", "meta": {"x": float("nan"), "container": "cup"}}], "drinking")
    assert list(df.columns) == list(INTERVAL_COLUMNS)
    row = df.iloc[0]
    assert row["duration_s"] == pytest.approx(3.5)
    assert row["detector_id"] == "drinking"
    assert str(row["start_utc"].tz) == "UTC"
    assert json.loads(row["meta_json"]) == {"x": None, "container": "cup"}


def test_make_timeseries_df_long_format():
    ts = make_timeseries_df([0.0, 1.0], {"a": [1.0, 2.0], "b": [3.0, 4.0]}, "det")
    assert list(ts.columns) == list(TIMESERIES_COLUMNS)
    assert len(ts) == 4 and set(ts["series"]) == {"a", "b"} and set(ts["detector_id"]) == {"det"}
