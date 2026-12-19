"""Synthetic head-movement rate, gravity removal, and headset-off labeling."""

from __future__ import annotations

import numpy as np
import pytest

from phoofflineeeganalysis.analysis.cross_session.head_motion import (
    FALLBACK_ACC_G,
    FALLBACK_ANG_DPS,
    accel_magnitude_deviation_g,
    desk_epoch_is_still,
    linear_accel_magnitude_g,
    noise_floor_thresholds,
    quaternion_angular_rate_dps,
    gyro_angular_rate_dps,
    score_head_motion,
)

SF = 32.0
N_CH = 14


def _time(seconds: float, sfreq: float = SF) -> np.ndarray:
    n = int(round(seconds * sfreq))
    return np.arange(n, dtype=np.float64) / sfreq


def _still_quat(n: int) -> np.ndarray:
    q = np.zeros((n, 4), dtype=np.float64)
    q[:, 0] = 1.0
    return q


def _gravity_acc(n: int) -> np.ndarray:
    acc = np.zeros((n, 3), dtype=np.float64)
    acc[:, 2] = 1.0
    return acc


def _yaw_quat(timestamps: np.ndarray, deg_per_s: float) -> np.ndarray:
    theta = np.deg2rad(deg_per_s) * timestamps
    q = np.zeros((timestamps.shape[0], 4), dtype=np.float64)
    q[:, 0] = np.cos(theta / 2.0)
    q[:, 3] = np.sin(theta / 2.0)
    return q


def _eeg_cq(timestamps: np.ndarray, *, cq: float, amplitude: float) -> tuple:
    n = int(timestamps.shape[0])
    eeg = amplitude * np.sin(2.0 * np.pi * 10.0 * timestamps)[:, None] * np.ones((1, N_CH))
    contact = np.full((n, N_CH), cq, dtype=np.float64)
    return eeg, contact


def test_still_quaternion_and_gravity_are_near_zero() -> None:
    t = _time(2.0)
    q = _still_quat(t.shape[0])
    acc = _gravity_acc(t.shape[0])
    rate = quaternion_angular_rate_dps(q, t)
    linear = linear_accel_magnitude_g(q, acc)
    deviation = accel_magnitude_deviation_g(acc)
    assert np.nanmax(np.abs(rate)) == pytest.approx(0.0, abs=1e-6)
    assert np.nanmax(linear) == pytest.approx(0.0, abs=1e-6)
    assert np.nanmax(deviation) == pytest.approx(0.0, abs=1e-6)


def test_known_yaw_rate_is_recovered() -> None:
    t = _time(2.0)
    q = _yaw_quat(t, 90.0)
    rate = quaternion_angular_rate_dps(q, t)
    finite = rate[np.isfinite(rate)]
    assert finite.size > 10
    assert float(np.median(finite)) == pytest.approx(90.0, rel=0.02)
    # Rotation about vertical leaves gravity on +Z, so linear accel stays ~0.
    acc = _gravity_acc(t.shape[0])
    linear = linear_accel_magnitude_g(q, acc)
    assert float(np.nanmax(linear)) == pytest.approx(0.0, abs=1e-6)


def test_terminal_off_head_spin_is_excluded_from_vigor() -> None:
    t = _time(20.0)
    q = _still_quat(t.shape[0])
    spin = t >= 16.0
    q[spin] = _yaw_quat(t[spin] - 16.0, 180.0)
    eeg, cq = _eeg_cq(t, cq=4.0, amplitude=40.0)
    eeg[spin] = 0.0
    cq[spin] = 0.0
    scored = score_head_motion(t, q, _gravity_acc(t.shape[0]), eeg_t=t, eeg=eeg, cq_t=t, cq=cq, ang_threshold_dps=FALLBACK_ANG_DPS, acc_threshold_g=FALLBACK_ACC_G)
    assert scored["never_worn"] == 0
    assert scored["terminal_off_sec"] == pytest.approx(4.0, abs=0.05)
    assert scored["ang_rms_dps"] == pytest.approx(0.0, abs=0.5)


def test_fully_still_absent_signal_is_never_worn() -> None:
    t = _time(20.0)
    eeg, cq = _eeg_cq(t, cq=0.0, amplitude=0.0)
    scored = score_head_motion(t, _still_quat(t.shape[0]), _gravity_acc(t.shape[0]), eeg_t=t, eeg=eeg, cq_t=t, cq=cq)
    assert scored["never_worn"] == 1
    assert scored["worn_sec"] == pytest.approx(0.0, abs=1e-6)
    assert scored["off_head_fraction"] == pytest.approx(1.0)


def test_still_worn_signal_stays_worn() -> None:
    t = _time(20.0)
    eeg, cq = _eeg_cq(t, cq=4.0, amplitude=40.0)
    scored = score_head_motion(t, _still_quat(t.shape[0]), _gravity_acc(t.shape[0]), eeg_t=t, eeg=eeg, cq_t=t, cq=cq)
    assert scored["never_worn"] == 0
    assert scored["off_head_sec"] == pytest.approx(0.0, abs=1e-6)
    assert scored["ang_bout_rate_per_min"] == pytest.approx(0.0, abs=1e-6)
    assert scored["static_frac_10s"] == pytest.approx(1.0, abs=0.02)
    assert scored["static_frac_30s"] == pytest.approx(0.0, abs=1e-6)


def test_short_mid_dropout_does_not_drop_the_movement() -> None:
    t = _time(20.0)
    q = _still_quat(t.shape[0])
    blip = (t >= 8.0) & (t < 10.0)
    q[blip] = _yaw_quat(t[blip] - 8.0, 180.0)
    eeg, cq = _eeg_cq(t, cq=4.0, amplitude=40.0)
    eeg[blip] = 0.0
    cq[blip] = 0.0
    scored = score_head_motion(t, q, _gravity_acc(t.shape[0]), eeg_t=t, eeg=eeg, cq_t=t, cq=cq, ang_threshold_dps=5.0)
    assert scored["off_head_sec"] == pytest.approx(0.0, abs=1e-6)
    assert scored["ang_rms_dps"] > 20.0
    assert scored["ang_bout_rate_per_min"] > 0.0


def test_series_and_bouts_roundtrip(tmp_path) -> None:
    from phoofflineeeganalysis.analysis.cross_session.head_motion import bout_intervals, prepare_motion_series
    from phoofflineeeganalysis.analysis.cross_session.head_motion_store import load_head_motion_bouts, load_head_motion_series, save_head_motion_bouts, save_head_motion_series

    t = _time(4.0)
    q = _still_quat(t.shape[0])
    eeg, cq = _eeg_cq(t, cq=4.0, amplitude=40.0)
    prepared = prepare_motion_series(t, _gravity_acc(t.shape[0]), quaternions=q, eeg_t=t, eeg=eeg, cq_t=t, cq=cq)
    xdf = tmp_path / "session" / "recording.xdf"
    save_head_motion_series(xdf, prepared, meas_date="2026-12-17T15:00:00+00:00", sfreq_hz=SF, root=tmp_path)
    loaded = load_head_motion_series(xdf, root=tmp_path)
    assert loaded is not None
    assert loaded["worn"].all()
    assert float(np.nanmax(loaded["ang_dps"])) == pytest.approx(0.0, abs=1e-6)
    assert loaded["epoch_off"].shape[0] == prepared["n_epochs"]
    intervals = bout_intervals(loaded["motion_t"], loaded["ang_dps"], loaded["lin_g"], loaded["worn"], ang_threshold_dps=5.0, acc_threshold_g=0.05)
    save_head_motion_bouts(xdf, intervals, ang_threshold_dps=5.0, acc_threshold_g=0.05, params_digest="test-digest", root=tmp_path)
    bouts = load_head_motion_bouts(xdf, root=tmp_path, params_digest="test-digest")
    assert bouts is not None
    assert set(np.unique(bouts["bout_kind"])).issubset({1, 2, 3})
    assert load_head_motion_bouts(xdf, root=tmp_path, params_digest="other") is None


def test_gyro_bias_and_impossible_spikes_are_removed() -> None:
    t = _time(2.0)
    gyro = np.tile(np.array([120.0, 0.0, 0.0]), (t.shape[0], 1))
    gyro[10, 0] = 5000.0
    rate = gyro_angular_rate_dps(gyro)
    assert not np.isfinite(rate[10])
    finite = rate[np.isfinite(rate)]
    assert float(np.max(np.abs(finite))) == pytest.approx(0.0, abs=1e-6)


def test_off_head_epoch_median_ignores_a_glitch() -> None:
    from phoofflineeeganalysis.analysis.cross_session.head_motion import off_head_epoch_medians

    t = np.arange(8, dtype=np.float64)
    values = np.array([0.4, 0.4, 0.4, 400.0, 0.5, 0.5, 0.5, 0.5])
    levels = off_head_epoch_medians(t, values, np.array([0.0, 4.0]), np.array([4.0, 8.0]), np.array([True, False]))
    assert levels.shape == (1,)
    assert float(levels[0]) == pytest.approx(0.4)


def test_noise_floor_uses_p99_or_fallback() -> None:
    floor = noise_floor_thresholds(np.full(40, 0.2), np.full(40, 0.01))
    assert floor["source"] == "never_worn_p99"
    assert floor["ang_threshold_dps"] == pytest.approx(0.2)
    assert floor["acc_threshold_g"] == pytest.approx(0.01)
    fallback = noise_floor_thresholds(np.array([1.0]), np.array([0.1]))
    assert fallback["source"] == "fallback"
    assert fallback["ang_threshold_dps"] == FALLBACK_ANG_DPS
    assert desk_epoch_is_still(np.full(10, 1.0), np.full(10, 0.01))
    assert not desk_epoch_is_still(np.full(10, 40.0), np.full(10, 0.01))
