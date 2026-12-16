"""Load IOGraph mouse samples from session XDF files into one detail frame."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Sequence, Union

import numpy as np
import pandas as pd


def load_iograph_detail_from_xdfs(xdf_paths: Sequence[Union[str, Path]]) -> pd.DataFrame:
    """Concatenate IOGraph_Mouse ``t,x,y`` (unix seconds) across XDF files."""
    frames: List[pd.DataFrame] = []
    for raw_path in xdf_paths:
        path = Path(raw_path)
        if not path.is_file():
            continue
        frame = _load_one(path)
        if frame is not None and len(frame):
            frames.append(frame)
    ## END for raw_path in xdf_paths...

    if not frames:
        return pd.DataFrame(columns=["t", "x", "y"])
    out = pd.concat(frames, ignore_index=True).sort_values("t", kind="stable").reset_index(drop=True)
    from phopymnehelper.iograph_data import IOGraphProcessor

    return IOGraphProcessor.ensure_kinematics_on_detail_df(out)


def _scalar(value) -> str:
    if isinstance(value, (list, tuple)) and value:
        return str(value[0])
    return "" if value is None else str(value)


def _load_one(path: Path) -> Optional[pd.DataFrame]:
    import pyxdf
    from phopylslhelper.easy_time_sync import lsl_stream_timestamps_to_unix_seconds
    from phopymnehelper.xdf_files import LabRecorderXDF

    streams, header = pyxdf.load_xdf(str(path), synchronize_clocks=False, verbose=False)
    ref_dt = LabRecorderXDF.get_reference_datetime_from_xdf_header(header if isinstance(header, dict) else {})
    parts: List[pd.DataFrame] = []
    for stream in streams or []:
        info = stream.get("info") or {}
        name = _scalar(info.get("name"))
        stream_type = _scalar(info.get("type"))
        if not LabRecorderXDF._is_iograph_stream(stream_type, name):
            continue
        series = np.asarray(stream.get("time_series"))
        stamps = np.asarray(stream.get("time_stamps"), dtype=float)
        if series.ndim != 2 or series.shape[0] == 0 or series.shape[0] != len(stamps):
            continue
        unix = np.asarray(lsl_stream_timestamps_to_unix_seconds(stream, stamps, fallback_reference_datetime=ref_dt), dtype=float)
        cols = ["x", "y"] if series.shape[1] >= 2 else [f"c{i}" for i in range(series.shape[1])]
        frame = pd.DataFrame(series[:, : len(cols)], columns=cols)
        frame["t"] = unix
        if {"x", "y"}.issubset(frame.columns):
            parts.append(frame[["t", "x", "y"]])
    ## END for stream in streams...

    if not parts:
        return None
    return pd.concat(parts, ignore_index=True)
