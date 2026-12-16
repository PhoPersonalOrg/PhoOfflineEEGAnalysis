"""Binge day pipeline persists epochs and a calendar index."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from phoofflineeeganalysis.binge_epochs.pipeline import compute_binge_day
from phoofflineeeganalysis.binge_epochs.store import BingeDayIndex, BingeEpochStore

TZ = ZoneInfo("America/Los_Angeles")


def _unix(hour: int, minute: int) -> float:
    return datetime(2026, 10, 8, hour, minute, tzinfo=TZ).timestamp()


def _moving(t0: float, t1: float) -> pd.DataFrame:
    t = np.arange(t0, t1, 1.0, dtype=float)
    return pd.DataFrame({"t": t, "x": np.arange(len(t), dtype=float) * 2.0, "y": np.zeros(len(t))})


def test_mouse_sleep_bout_round_trip(tmp_path):
    detail = _moving(_unix(0, 40), _unix(1, 20))
    first = compute_binge_day("2026-10-08", [], force=True, output_root=tmp_path, detail_df=detail, interaction_intervals_df=pd.DataFrame())
    assert first.status == "computed"
    assert first.n_intervals >= 1
    epochs = BingeEpochStore(tmp_path).load_intervals("2026-10-08")
    assert list(epochs.columns) == ["start_t", "stop_t", "label", "comment"]
    assert (epochs["label"] == "binge").all()
    assert (epochs["comment"] == "").all()
    index = BingeDayIndex(tmp_path).load_calendar_dataframe()
    assert int(index.iloc[0]["n_intervals"]) == first.n_intervals
    second = compute_binge_day("2026-10-08", [], output_root=tmp_path, detail_df=detail, interaction_intervals_df=pd.DataFrame())
    assert second.skipped is True


def test_interaction_focus_during_sleep_round_trip(tmp_path):
    focus = pd.DataFrame({
        "start_unix": [_unix(0, 40)],
        "end_unix": [_unix(1, 25)],
        "detector_id": ["app_focus"],
        "label": ["editor"],
    })
    result = compute_binge_day("2026-10-08", [], force=True, output_root=tmp_path, detail_df=pd.DataFrame(columns=["t", "x", "y"]), interaction_intervals_df=focus)
    assert result.n_intervals >= 1
    epochs = BingeEpochStore(tmp_path).load_intervals("2026-10-08")
    assert epochs.iloc[0]["label"] == "binge"
    assert epochs.iloc[0]["comment"] == ""
