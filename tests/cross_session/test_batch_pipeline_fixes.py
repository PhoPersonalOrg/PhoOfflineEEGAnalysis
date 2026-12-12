"""Regression tests for the batch pipeline: filename-keyed store rows, incremental backfill, NPZ time matching, input-driven fingerprints, node param filtering."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Mapping

import numpy as np
import pandas as pd

from phoofflineeeganalysis.analysis.cross_session.artifact_accessor import ArtifactAccessor
from phoofflineeeganalysis.analysis.cross_session.cohort_runner import CohortRunner
from phoofflineeeganalysis.analysis.cross_session.feature_store import SessionFeatureStore
from phoofflineeeganalysis.analysis.cross_session.protocol import CohortContext, CohortResult, CrossSessionAnalysis
from phoofflineeeganalysis.analysis.cross_session.registry import register_cross_session
from phoofflineeeganalysis.offline_data_manager.app_paths import DEFAULT_PROCESS_DEFAULTS, AppPaths
from phoofflineeeganalysis.offline_data_manager.service import OfflineDataManagerService
from phopymnehelper.analysis.computations.specific.base import SpecificComputationBase


def test_filename_keys_are_not_resolved_and_recording_xdf_rows_stay_distinct(tmp_path: Path) -> None:
    store = SessionFeatureStore(tmp_path / "features.sqlite")
    store.upsert_summary_row({"xdf_filename": "recording.xdf", "meas_date": "2026-12-08 10:00:00", "alpha_rel": 0.1})
    store.upsert_summary_row({"xdf_filename": "recording.xdf", "meas_date": "2026-12-09 10:00:00", "alpha_rel": 0.2})
    raw = store.list_rows()
    assert set(raw["xdf_path"]) == {"filename://recording.xdf"}
    df = store.load_frame()
    assert sorted(df["alpha_rel"].tolist()) == [0.1, 0.2]


def test_legacy_cwd_resolved_filename_keys_are_repaired(tmp_path: Path) -> None:
    db = tmp_path / "features.sqlite"
    SessionFeatureStore(db)
    with sqlite3.connect(str(db)) as conn:
        conn.execute("INSERT INTO session_feature_rows VALUES (?, ?, ?, ?, ?, ?)", (str(tmp_path / "filename:" / "a.xdf"), "session_summary_v1", "summary:a.xdf:x", None, "2026-12-01T00:00:00+00:00", "{}"))
    store = SessionFeatureStore(db)
    assert store.list_rows()["xdf_path"].tolist() == ["filename://a.xdf"]


def test_backfill_is_incremental(tmp_path: Path) -> None:
    store = SessionFeatureStore(tmp_path / "features.sqlite")
    csv = tmp_path / "2026-12-01_session_summaries.csv"
    pd.DataFrame([{"xdf_filename": "a.xdf", "meas_date": "2026-12-01 10:00:00", "alpha_rel": 0.1}]).to_csv(csv, index=False)
    assert store.backfill_from_summary_csvs([csv]) == 1
    assert store.backfill_from_summary_csvs([csv]) == 0
    assert store.backfill_from_summary_csvs([csv], only_changed=False) == 1


def test_npz_resolves_by_time_when_filename_has_no_stamp(tmp_path: Path) -> None:
    np.savez(tmp_path / "2026-12-09_spectrograms_2026-12-09T19-54-40.npz", s0_Sxx=np.zeros((1, 1, 1)))
    acc = ArtifactAccessor(outputs_root=tmp_path, timezone_name="America/Los_Angeles")
    # FlutterEpocEEG folder datetime: local wall-clock stored naive-as-UTC (11:54a PST == 19:54 UTC)
    hit = acc.resolve_spectrogram_npz({"xdf_filename": "recording.xdf", "recording_datetime": "2026-12-09T11:54:37+00:00"})
    assert hit is not None and hit.name.endswith("T19-54-40.npz")
    assert acc.resolve_spectrogram_npz({"xdf_filename": "recording.xdf", "recording_datetime": "2026-12-09T15:00:00+00:00"}) is None


@register_cross_session
class _FakeMean(CrossSessionAnalysis):
    id = "_fake_mean_batch_test"
    version = "1"
    requires_feature_sets = ("session_summary_v1",)
    default_params = {"timezone": "America/Los_Angeles"}


    def select(self, catalog, spec, params):
        return []


    def compute(self, ctx: CohortContext) -> CohortResult:
        return CohortResult(tables={"stats": pd.DataFrame([{"n": len(ctx.metrics)}])})


def test_new_summary_rows_invalidate_cohort_cache(tmp_path: Path) -> None:
    pickled = tmp_path / "pickled"
    pickled.mkdir()
    (tmp_path / "lab").mkdir()
    outputs = tmp_path / "outputs"
    summaries = outputs / "session_summaries"
    summaries.mkdir(parents=True)
    pd.DataFrame([{"xdf_filename": "a.xdf", "meas_date": "2026-11-16 20:00:00", "alpha_rel": 0.2}]).to_csv(summaries / "2026-11-20_session_summaries.csv", index=False)
    paths = AppPaths(lab_recorder_dirs=[tmp_path / "lab"], pickled_data_path=pickled, session_catalog_path=pickled / "sessions.sqlite", media_catalog_path=pickled / "media.sqlite", media_sources_yaml=tmp_path / "media_sources.yaml", process_defaults=dict(DEFAULT_PROCESS_DEFAULTS), config_yaml_path=tmp_path / "paths.yaml", local_yaml_path=tmp_path / "paths.local.yaml")
    runner = CohortRunner(service=OfflineDataManagerService(paths=paths), paths=paths, feature_store=SessionFeatureStore(pickled / "features.sqlite"), outputs_root=outputs, cache_root=outputs / "cache")
    out1 = runner.ensure_and_run("_fake_mean_batch_test", params={"days": 400}, export_pngs=False, export_html=False)
    assert int(out1["result"].tables["stats"].iloc[0]["n"]) == 1
    assert runner.ensure_and_run("_fake_mean_batch_test", params={"days": 400}, export_pngs=False, export_html=False)["from_cache"] is True
    runner.feature_store.upsert_summary_row({"xdf_filename": "b.xdf", "meas_date": "2026-11-17 20:00:00", "alpha_rel": 0.3}, xdf_path=tmp_path / "lab" / "b.xdf")
    out3 = runner.ensure_and_run("_fake_mean_batch_test", params={"days": 400}, export_pngs=False, export_html=False)
    assert out3["from_cache"] is False
    assert int(out3["result"].tables["stats"].iloc[0]["n"]) == 2


def test_accepted_kwargs_drops_global_params_for_strict_signatures() -> None:
    def strict(raw, *, window_s: float = 1.0) -> None:
        return None

    def loose(raw, **kwargs: Any) -> None:
        return None

    params: Mapping[str, Any] = {"window_s": 2.0, "mask_bad_annotated_times": False}
    assert SpecificComputationBase.accepted_kwargs(strict, params) == {"window_s": 2.0}
    assert SpecificComputationBase.accepted_kwargs(loose, params) == dict(params)
