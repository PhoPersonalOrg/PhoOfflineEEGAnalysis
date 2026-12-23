"""On-disk layout for eye-video results (same parquet layout as behavior_video)."""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Union

from phoofflineeeganalysis.behavior_video.store import BehaviorStore, video_feature_key


def default_eye_output_root() -> Path:
    from phoofflineeeganalysis.offline_data_manager.app_paths import default_repo_root

    return default_repo_root().joinpath("output", "eye_video")


class EyeStore(BehaviorStore):
    def __init__(self, root: Optional[Union[str, Path]] = None):
        super().__init__(root if root is not None else default_eye_output_root())


__all__ = ["default_eye_output_root", "video_feature_key", "EyeStore"]
