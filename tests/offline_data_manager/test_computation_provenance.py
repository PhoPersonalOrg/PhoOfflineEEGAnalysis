"""Tests for computation recipe, session_computations provenance, and coverage-derived status."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from phopymnehelper.analysis.computations.protocol import SessionFingerprint

from phoofflineeeganalysis.offline_data_manager.app_paths import DEFAULT_PROCESS_DEFAULTS, AppPaths
from phoofflineeeganalysis.offline_data_manager.computation_recipe import (
    default_required_goals,
    effective_goals,
    expected_cache_keys_for_session,
    normalize_recipe,
    optional_registered_goals,
    recipe_from_process_defaults,
    validate_extra_goals,
)
from phoofflineeeganalysis.offline_data_manager.session_catalog import SESSION_STATUSES, SessionCatalog
from phoofflineeeganalysis.offline_data_manager.service import OfflineDataManagerService


def test_recipe_effective_goals_defaults_and_extras() -> None:
    goals0 = effective_goals(None)
    assert goals0 == default_required_goals()
    assert "cognitive_spectral" in goals0
    assert "partial" in SESSION_STATUSES

    extras = list(optional_registered_goals())
    assert extras  # registry should expose nodes beyond the ordered defaults
    recipe = normalize_recipe({"extra_goals": [extras[0]]})
    goals1 = effective_goals(recipe)
    assert goals1[0] == goals0[0]
    assert extras[0] in goals1
    assert len(goals1) == len(goals0) + 1

    # Duplicating a default as "extra" is ignored
    assert validate_extra_goals([goals0[0], extras[0]]) == [extras[0]]


def test_recipe_rejects_unknown_extra() -> None:
    try:
        validate_extra_goals(["not_a_real_computation_node"])
        assert False, "expected ValueError"
    except ValueError:
        pass


def test_session_computations_coverage_and_status_derivation(tmp_path: Path) -> None:
    db = tmp_path / "sessions.sqlite"
    sc = SessionCatalog(db)
    xdf = tmp_path / "ses.xdf"
    xdf.write_bytes(b"XDF:")
    sc.upsert_session(xdf_path=xdf, status="discovered", recording_datetime=datetime(2026, 11, 12, 12, 0, tzinfo=timezone.utc))

    recipe = normalize_recipe(None)
    goals = list(effective_goals(recipe))
    session_fp = SessionFingerprint.from_path(xdf, mtime=xdf.stat().st_mtime)
    expected = expected_cache_keys_for_session(session_fp, recipe=recipe, goals=goals)

    cov0 = sc.computation_coverage(xdf, expected, required_goals=goals)
    assert cov0["n_present"] == 0
    assert set(cov0["missing"]) == set(goals)
    assert not cov0["complete"]
    assert sc.derive_status_from_coverage(cov0) == "discovered"

    # Record all but last goal as present
    for nid in goals[:-1]:
        meta = expected[nid]
        sc.record_computation(
            xdf,
            node_id=nid,
            cache_key_hex=meta["cache_key_hex"],
            params_json=meta.get("params_json"),
            params_digest=meta.get("params_digest"),
            node_version=meta.get("node_version"),
            protocol_version=meta.get("protocol_version"),
            dep_keys_json=meta.get("dep_keys_json"),
        )
    ## END for nid in goals[:-1]...

    cov_partial = sc.computation_coverage(xdf, expected, required_goals=goals)
    assert cov_partial["n_present"] == len(goals) - 1
    assert cov_partial["missing"] == [goals[-1]]
    assert sc.derive_status_from_coverage(cov_partial) == "partial"

    # Stale: wrong cache key for last goal
    sc.record_computation(xdf, node_id=goals[-1], cache_key_hex="deadbeefdeadbeef", params_json="{}")
    cov_stale = sc.computation_coverage(xdf, expected, required_goals=goals)
    assert goals[-1] in cov_stale["stale"]
    assert sc.derive_status_from_coverage(cov_stale) == "partial"

    # Complete with matching key
    sc.record_computation(
        xdf,
        node_id=goals[-1],
        cache_key_hex=expected[goals[-1]]["cache_key_hex"],
        params_json=expected[goals[-1]].get("params_json"),
        params_digest=expected[goals[-1]].get("params_digest"),
        node_version=expected[goals[-1]].get("node_version"),
        protocol_version=expected[goals[-1]].get("protocol_version"),
        dep_keys_json=expected[goals[-1]].get("dep_keys_json"),
    )
    cov_ok = sc.computation_coverage(xdf, expected, required_goals=goals)
    assert cov_ok["complete"]
    assert sc.derive_status_from_coverage(cov_ok) == "computed"
    assert sc.derive_status_from_coverage(cov_ok, has_export_artifact=True) == "exported"

    refreshed = sc.refresh_status_from_recipe(xdf, expected, required_goals=goals, params_json={"mask_bad_annotated_times": False})
    assert refreshed["status"] == "computed"
    cal = sc.load_calendar_dataframe()
    assert cal.iloc[0]["status"] == "computed"

    # Enabling an extra goal makes coverage incomplete
    extras = list(optional_registered_goals())
    expanded = normalize_recipe({"extra_goals": [extras[0]]})
    goals2 = list(effective_goals(expanded))
    expected2 = expected_cache_keys_for_session(session_fp, recipe=expanded, goals=goals2)
    cov2 = sc.computation_coverage(xdf, expected2, required_goals=goals2)
    assert not cov2["complete"]
    assert extras[0] in cov2["missing"]


def test_service_update_compute_options_recipe(tmp_path: Path) -> None:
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
    svc = OfflineDataManagerService(paths=paths)
    extras = list(optional_registered_goals())
    updated = svc.update_compute_options(
        {
            "computation_recipe": {
                "extra_goals": [extras[0]],
                "global_params": {"mask_bad_annotated_times": True},
            }
        },
        persist=False,
    )
    recipe = recipe_from_process_defaults(updated)
    assert extras[0] in recipe["extra_goals"]
    assert recipe["global_params"]["mask_bad_annotated_times"] is True
    assert extras[0] in effective_goals(recipe)
