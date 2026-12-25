"""Load a day's interaction intervals parquet when the interaction pipeline has written one."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional, Union

import pandas as pd

from phoofflineeeganalysis.interaction_events.store import InteractionStore, default_interaction_output_root


def load_interaction_intervals(day: Any, root: Optional[Union[str, Path]] = None) -> pd.DataFrame:
    """Return the day's interaction intervals, or an empty frame when the parquet is missing."""
    store = InteractionStore(root if root is not None else default_interaction_output_root())
    path = store.day_dir(day).joinpath("intervals.parquet")
    if not path.is_file():
        return pd.DataFrame(columns=["start_unix", "end_unix", "detector_id", "label"])
    return pd.read_parquet(path)
