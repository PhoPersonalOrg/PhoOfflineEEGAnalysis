"""Core types for cross-session (cohort) analyses."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Sequence, Tuple

import pandas as pd

if TYPE_CHECKING:
    from phoofflineeeganalysis.analysis.cross_session.artifact_accessor import ArtifactAccessor
    from phoofflineeeganalysis.offline_data_manager.session_catalog import SessionCatalog

DEFAULT_TIMEZONE = "America/Los_Angeles"
SESSION_SUMMARY_FEATURE_SET = "session_summary_v1"
LATERALIZATION_FEATURE_SET = "lateralization_v1"
HEAD_MOTION_FEATURE_SET = "head_motion_v1"


@dataclass(frozen=True)
class CohortSpec:
    """Session selection window for a cohort analysis."""

    start_local: Optional[date] = None
    end_local: Optional[date] = None
    weekdays: Optional[Tuple[int, ...]] = None
    timezone_name: str = DEFAULT_TIMEZONE
    xdf_paths: Optional[Tuple[Path, ...]] = None


@dataclass(frozen=True)
class SessionRef:
    """Lightweight session handle used inside a cohort run."""

    xdf_path: Path
    xdf_filename: str
    local_date: str
    weekday: int
    weekday_name: str
    recording_datetime_utc: Optional[str] = None
    cache_keys: Dict[str, str] = field(default_factory=dict)


@dataclass
class CohortResult:
    """Pure data product of ``compute()`` — tables only; no figures."""

    tables: Dict[str, pd.DataFrame] = field(default_factory=dict)
    meta: Dict[str, Any] = field(default_factory=dict)


@dataclass
class CohortContext:
    """Inputs available to ``CrossSessionAnalysis.compute``."""

    sessions: List[SessionRef]
    metrics: pd.DataFrame
    artifacts: "ArtifactAccessor"
    params: Dict[str, Any]
    output_dir: Path
    spec: CohortSpec
    catalog: Optional["SessionCatalog"] = None


class CrossSessionAnalysis:
    """Declarative cross-session analysis: select → ensure deps → compute → co-located viz."""

    id: str = ""
    version: str = "1"
    viz_version: str = "1"
    requires_session_goals: Tuple[str, ...] = ()
    requires_feature_sets: Tuple[str, ...] = (SESSION_SUMMARY_FEATURE_SET,)
    requires_artifacts: Tuple[str, ...] = ()  # e.g. ("spectrogram_npz",): artifact identities feed the data fingerprint
    default_params: Dict[str, Any] = {}

    def select(self, catalog: "SessionCatalog", spec: CohortSpec, params: Mapping[str, Any]) -> List[Path]:
        """Return XDF paths included in this cohort. Override for custom filters."""
        from phoofflineeeganalysis.analysis.cross_session.selection import list_sessions_in_local_window

        return list_sessions_in_local_window(catalog, start_local=spec.start_local, end_local=spec.end_local, weekdays=spec.weekdays or params.get("weekdays"), timezone_name=spec.timezone_name or params.get("timezone", DEFAULT_TIMEZONE), xdf_paths=spec.xdf_paths)

    def compute(self, ctx: CohortContext) -> CohortResult:
        raise NotImplementedError(f"{type(self).__name__}.compute must be implemented")


    def render_figures(self, result: CohortResult, *, out_dir: Path, params: Mapping[str, Any]) -> List[Path]:
        """Matplotlib Agg summary PNGs under out_dir/plots/. Default: no figures."""
        return []


    def build_interactive(self, result: CohortResult, *, params: Mapping[str, Any]) -> Any:
        """Return a Panel layout (or None). Runner saves embed HTML. Default: None."""
        return None


    def viewer_class(self) -> Optional[type]:
        """Optional Qt QWidget for Batch Lab (subclass CohortResultViewerBase). Default: None."""
        return None


    def merge_params(self, overrides: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        merged = dict(self.default_params or {})
        if overrides:
            merged.update(dict(overrides))
        return merged


__all__ = [
    "DEFAULT_TIMEZONE",
    "SESSION_SUMMARY_FEATURE_SET",
    "LATERALIZATION_FEATURE_SET",
    "HEAD_MOTION_FEATURE_SET",
    "CohortSpec",
    "SessionRef",
    "CohortResult",
    "CohortContext",
    "CrossSessionAnalysis",
]
