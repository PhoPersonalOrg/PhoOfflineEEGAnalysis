"""Tests for cross-session feature store, fingerprints, ensure partitioning, and cohort run+viz cache."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd
import pytest

from phoofflineeeganalysis.analysis.cross_session.cohort_runner import CohortRunner
from phoofflineeeganalysis.analysis.cross_session.feature_store import SessionFeatureStore
from phoofflineeeganalysis.analysis.cross_session.protocol import CohortContext, CohortResult, CohortSpec, CrossSessionAnalysis
from phoofflineeeganalysis.analysis.cross_session.registry import get_analysis, register_cross_session, registered_analysis_ids
from phoofflineeeganalysis.analysis.cross_session.result_cache import CohortResultCache, data_fingerprint, viz_fingerprint
from phoofflineeeganalysis.offline_data_manager.app_paths import DEFAULT_PROCESS_DEFAULTS, AppPaths
from phoofflineeeganalysis.offline_data_manager.session_catalog import SessionCatalog
from phoofflineeeganalysis.offline_data_manager.service import OfflineDataManagerService


def _write_summary_csv(path: Path, rows: List[Dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def test_feature_store_upsert_dedup_and_backfill(tmp_path: Path) -> None:
    store = SessionFeatureStore(tmp_path / "features.sqlite")
    store.upsert_summary_row({"xdf_filename": "a.xdf", "meas_date": "2026-11-16 20:00:00", "alpha_rel": 0.1, "duration_s": 10.0}, cache_key_hex="key1")
    store.upsert_summary_row({"xdf_filename": "a.xdf", "meas_date": "2026-11-16 20:00:00", "alpha_rel": 0.2, "duration_s": 10.0}, cache_key_hex="key1")
    store.upsert_summary_row({"xdf_filename": "a.xdf", "meas_date": "2026-11-16 20:00:00", "alpha_rel": 0.3, "duration_s": 10.0}, cache_key_hex="key2")
    df_all = store.list_rows()
    assert len(df_all) == 2
    df = store.load_frame(preferred_cache_keys={str(Path("filename://a.xdf").resolve()) if False else "filename://a.xdf": "key2"})
    # Without preferred match on synthetic path, keep last by computed_at
    df2 = store.load_frame()
    assert len(df2) == 1
    assert float(df2.iloc[0]["alpha_rel"]) == 0.3

    older = _write_summary_csv(tmp_path / "2026-11-20_session_summaries.csv", [{"xdf_filename": "b.xdf", "meas_date": "2026-11-17 18:00:00", "alpha_rel": 0.4, "duration_s": 5.0}])
    newer = _write_summary_csv(tmp_path / "2026-11-23_session_summaries.csv", [{"xdf_filename": "b.xdf", "meas_date": "2026-11-17 18:00:00", "alpha_rel": 0.5, "duration_s": 5.0}])
    n = store.backfill_from_summary_csvs([older, newer])
    assert n >= 1
    df3 = store.load_frame()
    b = df3.loc[df3["xdf_filename"] == "b.xdf"]
    assert len(b) == 1
    assert float(b.iloc[0]["alpha_rel"]) == 0.5


def test_data_and_viz_fingerprint_stability() -> None:
    fp1 = data_fingerprint(analysis_id="demo", version="1", params={"days": 92}, session_cache_keys=["a|k1", "b|k2"])
    fp2 = data_fingerprint(analysis_id="demo", version="1", params={"days": 92}, session_cache_keys=["b|k2", "a|k1"])
    assert fp1 == fp2
    fp3 = data_fingerprint(analysis_id="demo", version="1", params={"days": 93}, session_cache_keys=["a|k1", "b|k2"])
    assert fp1 != fp3
    v1 = viz_fingerprint(data_fp=fp1, viz_version="1", export_pngs=True, export_html=True)
    v2 = viz_fingerprint(data_fp=fp1, viz_version="2", export_pngs=True, export_html=True)
    assert v1 != v2


def test_result_cache_roundtrip_and_viz_reresh(tmp_path: Path) -> None:
    cache = CohortResultCache(tmp_path / "cache")
    result = CohortResult(tables={"stats": pd.DataFrame([{"metric": "alpha_rel", "n_pairs": 2}])}, meta={"n": 1})
    data_fp = "abc123deadbeef00"
    cache.save_result("demo", data_fp, result)
    loaded = cache.load_result("demo", data_fp)
    assert loaded is not None
    assert list(loaded.tables.keys()) == ["stats"]
    assert int(loaded.tables["stats"].iloc[0]["n_pairs"]) == 2

    viz_fp = viz_fingerprint(data_fp=data_fp, viz_version="1", export_pngs=True, export_html=False)
    png = tmp_path / "plot.png"
    png.write_bytes(b"PNG")
    cache.save_viz_manifest("demo", data_fp, viz_fp, png_paths=[png], html_path=None)
    assert cache.has_viz("demo", data_fp, viz_fp)
    man = cache.load_viz_manifest("demo", data_fp, viz_fp)
    assert man is not None
    assert len(man["png_paths"]) == 1


@register_cross_session
class _FakeTrend(CrossSessionAnalysis):
    id = "_fake_trend_test"
    version = "1"
    viz_version = "1"
    requires_session_goals = ()
    requires_feature_sets = ("session_summary_v1",)
    default_params = {"timezone": "America/Los_Angeles", "days": 30}


    def select(self, catalog, spec, params):
        return []


    def compute(self, ctx: CohortContext) -> CohortResult:
        metrics = ctx.metrics
        daily = metrics.copy() if metrics is not None else pd.DataFrame()
        stats = pd.DataFrame([{"metric": "alpha_rel", "mean": float(daily["alpha_rel"].mean()) if not daily.empty and "alpha_rel" in daily.columns else float("nan")}])
        return CohortResult(tables={"daily": daily, "stats": stats}, meta={"n": len(daily)})


    def render_figures(self, result: CohortResult, *, out_dir: Path, params):
        plots = Path(out_dir) / "plots"
        plots.mkdir(parents=True, exist_ok=True)
        p = plots / "fake.png"
        p.write_bytes(b"fake")
        return [p]


def test_end_to_end_fake_cohort_with_feature_store_and_viz_cache(tmp_path: Path) -> None:
    pickled = tmp_path / "pickled"
    pickled.mkdir()
    outputs = tmp_path / "outputs"
    summaries = outputs / "session_summaries"
    summaries.mkdir(parents=True)
    _write_summary_csv(
        summaries / "2026-11-23_session_summaries.csv",
        [
            {"xdf_filename": "mon.xdf", "meas_date": "2026-11-16 20:00:00", "alpha_rel": 0.2, "duration_s": 60.0, "theta_rel": 0.1},
            {"xdf_filename": "tue.xdf", "meas_date": "2026-11-17 20:00:00", "alpha_rel": 0.3, "duration_s": 60.0, "theta_rel": 0.1},
        ],
    )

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
    svc = OfflineDataManagerService(paths=paths)
    store = SessionFeatureStore(pickled / "computation_cache" / "session_features.sqlite")
    runner = CohortRunner(service=svc, paths=paths, feature_store=store, outputs_root=outputs, cache_root=outputs / "cross_session_cache")

    out1 = runner.ensure_and_run("_fake_trend_test", params={"days": 400}, output_dir=outputs / "fake1", export_pngs=True, export_html=False, skip_ensure=True)
    assert out1["from_cache"] is False
    assert out1["n_sessions"] == 0  # empty catalog selection
    assert "stats" in out1["csv_paths"]
    assert len(out1["png_paths"]) == 1
    assert float(out1["result"].tables["stats"].iloc[0]["mean"]) == pytest.approx(0.25)

    out2 = runner.ensure_and_run("_fake_trend_test", params={"days": 400}, output_dir=outputs / "fake2", export_pngs=True, export_html=False, skip_ensure=True)
    assert out2["from_cache"] is True
    assert out2["data_fingerprint"] == out1["data_fingerprint"]

    # viz_version bump forces viz re-render without recomputing tables
    analysis = get_analysis("_fake_trend_test")
    analysis.viz_version = "2"
    out3 = runner.ensure_and_run(analysis, params={"days": 400}, output_dir=outputs / "fake3", export_pngs=True, export_html=False, skip_ensure=True, refresh_viz=False)
    assert out3["from_cache"] is True
    assert out3["viz_from_cache"] is False


def test_partition_coverage_with_empty_goals(tmp_path: Path) -> None:
    paths = AppPaths(
        lab_recorder_dirs=[tmp_path / "lab"],
        pickled_data_path=tmp_path / "pickled",
        session_catalog_path=tmp_path / "sessions.sqlite",
        media_catalog_path=tmp_path / "media.sqlite",
        media_sources_yaml=tmp_path / "media_sources.yaml",
        process_defaults=dict(DEFAULT_PROCESS_DEFAULTS),
        config_yaml_path=tmp_path / "paths.yaml",
        local_yaml_path=tmp_path / "paths.local.yaml",
    )
    (tmp_path / "lab").mkdir()
    (tmp_path / "pickled").mkdir()
    svc = OfflineDataManagerService(paths=paths)
    xdf = tmp_path / "lab" / "ses.xdf"
    xdf.write_bytes(b"XDF:")
    svc.session_catalog.upsert_session(xdf_path=xdf, status="discovered", recording_datetime=datetime(2026, 11, 12, 12, 0, tzinfo=timezone.utc))
    runner = CohortRunner(service=svc, paths=paths, outputs_root=tmp_path / "out", cache_root=tmp_path / "cache")
    parts = runner.partition_coverage([xdf], goals=[])
    assert parts["present"] == [xdf]
    assert parts["missing"] == []
    assert parts["stale"] == []


def test_builtin_analyses_register() -> None:
    from phoofflineeeganalysis.analysis.cross_session.registry import ensure_default_analyses

    ensure_default_analyses()
    ids = registered_analysis_ids()
    assert "monday_tuesday_pair" in ids
    assert "weekday_linear_trend" in ids
    assert "within_day_early_late" in ids
    assert "lateralization_trends" in ids


def test_batch_lab_run_cross_session(tmp_path: Path) -> None:
    from phoofflineeeganalysis.batch_lab.context import BatchLabContext

    pickled = tmp_path / "pickled"
    pickled.mkdir()
    outputs = tmp_path / "outputs"
    summaries = outputs / "session_summaries"
    summaries.mkdir(parents=True)
    _write_summary_csv(
        summaries / "2026-11-23_session_summaries.csv",
        [
            {"xdf_filename": "mon.xdf", "meas_date": "2026-11-16 20:00:00", "alpha_rel": 0.2, "duration_s": 60.0},
            {"xdf_filename": "tue.xdf", "meas_date": "2026-11-17 20:00:00", "alpha_rel": 0.25, "duration_s": 60.0},
        ],
    )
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
    lab = BatchLabContext.from_paths(paths, selection=[])
    # Point runner outputs via monkeypatch on CohortRunner defaults by calling analysis compute path through ensure_and_run with custom runner — use lab API with skip and inject store via service paths
    from phoofflineeeganalysis.analysis.cross_session.cohort_runner import CohortRunner
    from phoofflineeeganalysis.analysis.cross_session.feature_store import SessionFeatureStore

    store = SessionFeatureStore(pickled / "computation_cache" / "session_features.sqlite")
    runner = CohortRunner(service=lab.service, paths=paths, feature_store=store, outputs_root=outputs, cache_root=outputs / "cross_session_cache")
    out = runner.ensure_and_run("monday_tuesday_pair", params={"days": 400}, output_dir=outputs / "mt", export_pngs=False, export_html=False, skip_ensure=True)
    assert "pairs" in out["result"].tables
    # Also exercise lab.run_cross_session wiring (may use default outputs root; skip ensure)
    lab_out = lab.run_cross_session("monday_tuesday_pair", days=400, export_pngs=False, export_html=False, skip_ensure=True, output_dir=outputs / "mt_lab")
    assert lab_out["analysis_id"] == "monday_tuesday_pair"
    assert "viewer_class" in lab_out


def test_monday_tuesday_compute_from_metrics_only(tmp_path: Path) -> None:
    from phoofflineeeganalysis.analysis.cross_session.analyses.monday_tuesday_pair import MondayTuesdayPair
    from phoofflineeeganalysis.analysis.cross_session.artifact_accessor import ArtifactAccessor

    metrics = pd.DataFrame([
        {"xdf_filename": "a.xdf", "meas_date": "2026-11-16 20:00:00", "duration_s": 100.0, "alpha_rel": 0.2, "theta_rel": 0.1},
        {"xdf_filename": "b.xdf", "meas_date": "2026-11-17 20:00:00", "duration_s": 100.0, "alpha_rel": 0.3, "theta_rel": 0.1},
    ])
    # 2026-11-16 is Monday, 2026-11-17 is Tuesday (UTC evening -> still Mon/Tue in LA)
    analysis = MondayTuesdayPair()
    from phoofflineeeganalysis.analysis.cross_session.metrics import enrich_metrics_with_local_time

    metrics = enrich_metrics_with_local_time(metrics, timezone_name="America/Los_Angeles")
    ctx = CohortContext(sessions=[], metrics=metrics, artifacts=ArtifactAccessor(outputs_root=tmp_path), params=analysis.merge_params({"timezone": "America/Los_Angeles"}), output_dir=tmp_path, spec=CohortSpec())
    result = analysis.compute(ctx)
    assert "pairs" in result.tables
    assert "stats" in result.tables
    pngs = analysis.render_figures(result, out_dir=tmp_path, params=analysis.default_params)
    assert isinstance(pngs, list)
