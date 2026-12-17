"""Registry of CrossSessionAnalysis subclasses."""

from __future__ import annotations

from typing import Dict, List, Optional, Type

from phoofflineeeganalysis.analysis.cross_session.protocol import CrossSessionAnalysis

_REGISTRY: Dict[str, Type[CrossSessionAnalysis]] = {}


def register_cross_session(cls: Type[CrossSessionAnalysis]) -> Type[CrossSessionAnalysis]:
    """Class decorator: register an analysis by its ``id``."""
    aid = getattr(cls, "id", "") or ""
    if not aid:
        raise ValueError(f"CrossSessionAnalysis {cls!r} missing id")
    _REGISTRY[str(aid)] = cls
    return cls


def get_analysis_class(analysis_id: str) -> Optional[Type[CrossSessionAnalysis]]:
    return _REGISTRY.get(str(analysis_id))


def get_analysis(analysis_id: str) -> CrossSessionAnalysis:
    cls = get_analysis_class(analysis_id)
    if cls is None:
        raise KeyError(f"Unknown cross-session analysis {analysis_id!r}; registered={registered_analysis_ids()}")
    return cls()


def registered_analysis_ids() -> List[str]:
    return sorted(_REGISTRY.keys())


def ensure_default_analyses() -> None:
    """Import built-in analysis modules so they self-register."""
    # Local imports avoid circular deps at package import time.
    from phoofflineeeganalysis.analysis.cross_session.analyses import head_motion_trends as _hmt  # noqa: F401
    from phoofflineeeganalysis.analysis.cross_session.analyses import lateralization_trends as _lat  # noqa: F401
    from phoofflineeeganalysis.analysis.cross_session.analyses import monday_tuesday_pair as _mtp  # noqa: F401
    from phoofflineeeganalysis.analysis.cross_session.analyses import weekday_linear_trend as _wlt  # noqa: F401
    from phoofflineeeganalysis.analysis.cross_session.analyses import within_day_early_late as _wde  # noqa: F401


__all__ = [
    "register_cross_session",
    "get_analysis_class",
    "get_analysis",
    "registered_analysis_ids",
    "ensure_default_analyses",
]
