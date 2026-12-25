"""``--result-json`` writes the step summary without running a session."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_batch_pipeline as pipeline


def test_default_all_includes_modality_steps() -> None:
    assert pipeline.DEFAULT_ALL_STEPS == ["discover", "media", "transcripts-db", "backfill", "compute", "binge", "behavior", "screen", "interaction", "eye", "run"]


def test_result_json_flag_and_roundtrip(tmp_path: Path) -> None:
    dest = tmp_path / "nested" / "summary.json"
    args = pipeline.build_parser().parse_args(["status", "--start", "2026-12-01", "--end", "2026-12-02", "--result-json", str(dest)])
    assert args.result_json == str(dest)
    assert args.cmd == "status"
    summary = [
        {"step": "status", "ok": True, "seconds": 0.2, "info": {"n_sessions": 1, "artifacts": [pipeline.artifact_record("eeg", "status", "2026-12-01..2026-12-02", "csv", tmp_path / "status.csv", {"n_sessions": 1, "n_need": 0})]}},
        {"step": "compute", "ok": False, "seconds": 1.5, "info": "RuntimeError: boom"},
    ]
    pipeline.write_result_json(Path(args.result_json), summary)
    loaded = json.loads(dest.read_text(encoding="utf-8"))
    assert loaded[0]["ok"] is True
    assert loaded[0]["info"]["artifacts"][0]["kind"] == "csv"
    assert loaded[0]["info"]["artifacts"][0]["path"].endswith("status.csv")
    assert loaded[1]["ok"] is False
    assert "boom" in loaded[1]["info"]
