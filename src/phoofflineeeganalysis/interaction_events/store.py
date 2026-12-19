"""On-disk layout for interaction-event analysis.

    <root>/days/<YYYY-MM-DD>/intervals.parquet
    <root>/days/<YYYY-MM-DD>/timeseries.parquet
    <root>/days/<YYYY-MM-DD>/events.parquet
    <root>/days/<YYYY-MM-DD>/manifest.json
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

import pandas as pd

from phoofflineeeganalysis.behavior_video.intervals import empty_intervals_df, empty_timeseries_df
from phoofflineeeganalysis.behavior_video.timeutils import parse_day, utc_now_iso
from phoofflineeeganalysis.interaction_events.parse import EVENT_COLUMNS


def default_interaction_output_root() -> Path:
    from phoofflineeeganalysis.offline_data_manager.app_paths import default_repo_root

    return default_repo_root().joinpath("output", "interaction_events")


def _empty_events_df() -> pd.DataFrame:
    df = pd.DataFrame({c: pd.Series(dtype="object") for c in EVENT_COLUMNS})
    df["wall_clock_unix"] = pd.Series(dtype="float64")
    df["lsl_local_clock"] = pd.Series(dtype="float64")
    return df[EVENT_COLUMNS]


class InteractionStore:
    def __init__(self, root: Optional[Union[str, Path]] = None):
        self.root = Path(root) if root else default_interaction_output_root()


    def day_dir(self, day: Any) -> Path:
        return self.root.joinpath("days", parse_day(day).isoformat())


    @classmethod
    def _read_json(cls, path: Path) -> Dict[str, Any]:
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}


    @classmethod
    def _write_json(cls, path: Path, data: Mapping[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(dict(data), indent=2, default=str, sort_keys=True), encoding="utf-8")
        tmp.replace(path)


    def write_day(self, day: Any, intervals: pd.DataFrame, timeseries: pd.DataFrame, events: pd.DataFrame, manifest: Mapping[str, Any]) -> Path:
        ddir = self.day_dir(day)
        ddir.mkdir(parents=True, exist_ok=True)
        for name, df in (("intervals", intervals), ("timeseries", timeseries), ("events", events)):
            out = ddir.joinpath(f"{name}.parquet")
            tmp = out.with_suffix(".parquet.tmp")
            df.to_parquet(tmp, index=False)
            tmp.replace(out)
        ## END for name, df in (...)...

        self._write_json(ddir.joinpath("manifest.json"), {**dict(manifest), "written_at": utc_now_iso()})
        return ddir


    def load_day(self, day: Any) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, Dict[str, Any]]:
        ddir = self.day_dir(day)
        intervals = pd.read_parquet(ddir.joinpath("intervals.parquet")) if ddir.joinpath("intervals.parquet").exists() else empty_intervals_df()
        timeseries = pd.read_parquet(ddir.joinpath("timeseries.parquet")) if ddir.joinpath("timeseries.parquet").exists() else empty_timeseries_df()
        events = pd.read_parquet(ddir.joinpath("events.parquet")) if ddir.joinpath("events.parquet").exists() else _empty_events_df()
        return intervals, timeseries, events, self._read_json(ddir.joinpath("manifest.json"))


    def has_day(self, day: Any) -> bool:
        return self.day_dir(day).joinpath("intervals.parquet").exists()


    def list_days(self) -> List[str]:
        days_root = self.root.joinpath("days")
        if not days_root.is_dir():
            return []
        return sorted(p.name for p in days_root.iterdir() if p.is_dir() and (p / "intervals.parquet").exists())


__all__ = ["InteractionStore", "default_interaction_output_root"]
