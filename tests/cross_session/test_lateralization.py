"""Synthetic tests for homologous-pair laterality gating and CQ residualization."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from phoofflineeeganalysis.analysis.cross_session.analyses.lateralization_trends import LateralizationTrends, format_clock_12h
from phoofflineeeganalysis.analysis.cross_session.cohort_runner import CohortRunner
from phoofflineeeganalysis.analysis.cross_session.feature_store import SessionFeatureStore
from phoofflineeeganalysis.analysis.cross_session.lateralization import compare_raw_and_controlled_slopes, pair_column, score_homologous_pairs, step_hold_align
from phoofflineeeganalysis.analysis.cross_session.protocol import LATERALIZATION_FEATURE_SET, SESSION_SUMMARY_FEATURE_SET, CohortContext, CohortSpec
from phoofflineeeganalysis.offline_data_manager.app_paths import DEFAULT_PROCESS_DEFAULTS, AppPaths
from phoofflineeeganalysis.offline_data_manager.service import OfflineDataManagerService

SFREQ = 128.0
EPOCHS = 40
PAIR = (("F3", "F4", "frontal_f3f4"),)


def _signals(amp_left: float, amp_right: float, *, n_epochs: int = EPOCHS, cq_left: float = 3.0, cq_right: float = 3.0, freq: float = 10.0) -> dict:
    n = int(n_epochs * SFREQ * 2.0)
    t = np.arange(n) / SFREQ
    return {
        "eeg": {"F3": amp_left * np.sin(2.0 * np.pi * freq * t), "F4": amp_right * np.sin(2.0 * np.pi * freq * t + 0.4)},
        "cq": {"F3": np.full(n, cq_left), "F4": np.full(n, cq_right)},
        "n": n,
    }


def _score(built: dict, **kwargs) -> dict:
    return score_homologous_pairs(built["eeg"], built["cq"], SFREQ, pairs=PAIR, **kwargs)


def test_equal_alpha_laterality_is_zero() -> None:
    scored = _score(_signals(10.0, 10.0))
    assert scored[pair_column("frontal_f3f4", "alpha_ln")] == pytest.approx(0.0, abs=1e-6)
    assert scored[pair_column("frontal_f3f4", "n_valid_epochs")] == EPOCHS


def test_doubled_right_alpha_is_ln_four() -> None:
    scored = _score(_signals(10.0, 20.0))
    assert scored[pair_column("frontal_f3f4", "alpha_ln")] == pytest.approx(np.log(4.0), rel=0.02)


def test_unilateral_low_cq_is_missing_not_extreme() -> None:
    built = _signals(10.0, 10.0, cq_left=0.5, cq_right=4.0)
    scored = _score(built)
    alpha = scored[pair_column("frontal_f3f4", "alpha_ln")]
    assert scored[pair_column("frontal_f3f4", "n_valid_epochs")] == 0
    assert np.isnan(alpha)


def test_flat_left_channel_is_rejected() -> None:
    built = _signals(0.01, 10.0)
    scored = _score(built)
    assert scored[pair_column("frontal_f3f4", "n_valid_epochs")] == 0
    assert np.isnan(scored[pair_column("frontal_f3f4", "alpha_ln")])


def test_amplitude_outlier_epoch_is_dropped() -> None:
    built = _signals(10.0, 10.0)
    built["eeg"]["F3"] = built["eeg"]["F3"].copy()
    built["eeg"]["F3"][10] = 5000.0
    scored = _score(built)
    assert scored[pair_column("frontal_f3f4", "n_valid_epochs")] == EPOCHS - 1
    assert scored[pair_column("frontal_f3f4", "alpha_ln")] == pytest.approx(0.0, abs=1e-5)


def test_motion_fraction_rejects_epoch() -> None:
    built = _signals(10.0, 10.0)
    epoch_len = int(SFREQ * 2.0)
    motion = np.zeros(built["n"], dtype=bool)
    for start in range(0, built["n"], epoch_len):
        motion[start:start + int(0.3 * epoch_len)] = True
    ## END for start in range(0, built["n"], epoch_len)...

    scored = _score(built, motion_bad=motion)
    assert scored[pair_column("frontal_f3f4", "n_valid_epochs")] == 0
    assert np.isnan(scored[pair_column("frontal_f3f4", "alpha_ln")])


def test_below_epoch_floor_stays_missing() -> None:
    scored = _score(_signals(10.0, 20.0, n_epochs=10), min_valid_epochs=30)
    assert scored[pair_column("frontal_f3f4", "n_valid_epochs")] == 10
    assert np.isnan(scored[pair_column("frontal_f3f4", "alpha_ln")])


def test_early_and_late_halves_are_separate() -> None:
    built = _signals(10.0, 10.0)
    epoch_len = int(SFREQ * 2.0)
    built["eeg"]["F4"] = built["eeg"]["F4"].copy()
    built["eeg"]["F4"][20 * epoch_len:] *= 2.0
    scored = _score(built)
    assert scored[pair_column("frontal_f3f4", "alpha_early")] == pytest.approx(0.0, abs=1e-5)
    assert scored[pair_column("frontal_f3f4", "alpha_late")] == pytest.approx(np.log(4.0), rel=0.02)


def test_volt_scale_matches_microvolt_score() -> None:
    micro = _score(_signals(10.0, 20.0))
    volts = _signals(10.0e-6, 20.0e-6)
    scored = _score(volts)
    assert scored["eeg_unit"] == "volts_to_uv"
    assert scored[pair_column("frontal_f3f4", "alpha_ln")] == pytest.approx(micro[pair_column("frontal_f3f4", "alpha_ln")], rel=1e-6, abs=1e-6)


def test_step_hold_align_matches_quality_lookup() -> None:
    aligned = step_hold_align(np.array([1.0, 2.0, 4.0]), np.array([10.0, 20.0, 40.0]), np.array([0.0, 1.0, 1.5, 3.0, 4.0]))
    assert np.isnan(aligned[0])
    np.testing.assert_allclose(aligned[1:], [10.0, 10.0, 20.0, 40.0])


def test_cq_imbalance_removes_planted_time_trend() -> None:
    rng = np.random.default_rng(1)
    time_x = np.arange(40, dtype=float)
    cq_imbalance = 0.08 * time_x + rng.normal(0.0, 0.25, size=40)
    y = cq_imbalance.copy()
    min_cq = np.full(40, 2.5)
    log_alpha = rng.normal(1.0, 0.05, size=40)
    fit = compare_raw_and_controlled_slopes(y, time_x, cq_imbalance, min_cq, log_alpha)
    assert abs(fit["slope_raw"]) > 0.04
    assert fit["p_raw"] < 0.05
    assert abs(fit["slope_controlled"]) < 0.02


def test_clock_12h_labels() -> None:
    assert format_clock_12h("2026-01-01T16:55:00+00:00") == "8:55a"
    assert format_clock_12h("2026-01-02T08:05:00+00:00") == "12:05a"
    assert format_clock_12h("2026-06-01T19:00:00+00:00") == "12:00p"


def test_calendar_trend_lost_after_cq_control(tmp_path: Path) -> None:
    rng = np.random.default_rng(2)
    rows = []
    for day in range(16):
        cq = 0.05 * day + float(rng.normal(0.0, 0.08))
        stamp = datetime(2026, 3, 1, 16, 0, tzinfo=timezone.utc) + timedelta(days=day)
        rows.append({
            "xdf_filename": f"day{day}.xdf",
            "meas_date": stamp.isoformat(),
            "duration_s": 3600.0,
            "frontal_f3f4_alpha_ln": cq,
            "frontal_f3f4_theta_ln": 0.0,
            "frontal_f3f4_beta_ln": 0.0,
            "frontal_f3f4_cq_imbalance": cq,
            "frontal_f3f4_min_cq": 2.4,
            "frontal_f3f4_log_total_alpha": 1.2,
            "frontal_f3f4_valid_fraction": 0.75,
            "frontal_f3f4_alpha_early": 0.0,
            "frontal_f3f4_alpha_late": 0.0,
            "frontal_f3f4_cq_imbalance_early": 0.0,
            "frontal_f3f4_cq_imbalance_late": 0.0,
            "frontal_f3f4_min_cq_early": 2.4,
            "frontal_f3f4_min_cq_late": 2.4,
            "frontal_f3f4_log_total_alpha_early": 1.2,
            "frontal_f3f4_log_total_alpha_late": 1.2,
            "frontal_f3f4_n_valid_early": 20,
            "frontal_f3f4_n_valid_late": 20,
        })
    ## END for day in range(16)...

    ctx = CohortContext(sessions=[], metrics=pd.DataFrame(rows), artifacts=None, params={"timezone": "America/Los_Angeles"}, output_dir=tmp_path, spec=CohortSpec())
    result = LateralizationTrends().compute(ctx)
    trends = result.tables["trends"]
    row = trends.loc[(trends["series"] == "calendar") & (trends["pair"] == "frontal_f3f4") & (trends["band"] == "alpha")].iloc[0]
    assert row["reading"] == "raw only (lost after CQ control)"
    assert abs(float(row["slope_controlled"])) < 0.02
    assert "approach/withdrawal" in result.meta["caveat"]


def test_summary_csv_backfill_does_not_enter_lateralization_set(tmp_path: Path) -> None:
    pickled = tmp_path / "pickled"
    pickled.mkdir()
    outputs = tmp_path / "outputs"
    summaries = outputs / "session_summaries"
    summaries.mkdir(parents=True)
    pd.DataFrame([{"xdf_filename": "a.xdf", "meas_date": "2026-11-16 20:00:00", "alpha_rel": 0.2, "duration_s": 60.0}]).to_csv(summaries / "2026-11-23_session_summaries.csv", index=False)
    paths = AppPaths(
        lab_recorder_dirs=[tmp_path / "lab"],
        pickled_data_path=pickled,
        session_catalog_path=pickled / "sessions.sqlite",
        media_catalog_path=pickled / "media.sqlite",
        media_sources_yaml=tmp_path / "media_sources.yaml",
        process_defaults=dict(DEFAULT_PROCESS_DEFAULTS),
        config_yaml_path=tmp_path / "paths.yaml",
        local_yaml_path=tmp_path / "paths.local.yaml",
    )
    (tmp_path / "lab").mkdir()
    store = SessionFeatureStore(pickled / "computation_cache" / "session_features.sqlite")
    runner = CohortRunner(service=OfflineDataManagerService(paths=paths), paths=paths, feature_store=store, outputs_root=outputs, cache_root=outputs / "cache")
    runner._load_metrics([], [LATERALIZATION_FEATURE_SET], timezone_name="America/Los_Angeles")
    assert store.list_rows(feature_set_id=LATERALIZATION_FEATURE_SET).empty
    runner._load_metrics([], [SESSION_SUMMARY_FEATURE_SET], timezone_name="America/Los_Angeles")
    assert len(store.list_rows(feature_set_id=SESSION_SUMMARY_FEATURE_SET)) >= 1
