"""Batch artifact round-trip for cognitive_spectral arrays."""

from __future__ import annotations

import numpy as np

from phoofflineeeganalysis.batch_lab.artifact_store import BatchArtifactStore


def test_cognitive_spectral_artifact_save_load(tmp_path):
    store = BatchArtifactStore(tmp_path)
    result = {
        "times": np.linspace(0, 10, 11),
        "aperiodic_exponent": np.linspace(1.0, 1.2, 11),
        "iaf_hz": np.full(11, 10.0),
        "alpha_beta_ratio": np.ones(11),
        "posterior_alpha_suppression_db": np.zeros(11),
        "session_iaf_hz": 10.0,
        "n_windows": 11,
        "method": "specparam",
    }
    store.save("cognitive_spectral", "abc123", result)
    loaded = store.load("cognitive_spectral", "abc123")
    assert loaded is not None
    assert loaded["n_windows"] == 11
    assert np.allclose(loaded["times"], result["times"])
    assert np.allclose(loaded["aperiodic_exponent"], result["aperiodic_exponent"])
    assert float(loaded["session_iaf_hz"]) == 10.0