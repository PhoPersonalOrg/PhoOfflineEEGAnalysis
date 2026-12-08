"""Cross-session (cohort) analysis framework."""

from phoofflineeeganalysis.analysis.cross_session.cohort_runner import CohortRunner
from phoofflineeeganalysis.analysis.cross_session.feature_store import SessionFeatureStore
from phoofflineeeganalysis.analysis.cross_session.protocol import CohortContext, CohortResult, CohortSpec, CrossSessionAnalysis, SessionRef
from phoofflineeeganalysis.analysis.cross_session.registry import ensure_default_analyses, get_analysis, register_cross_session, registered_analysis_ids

__all__ = [
    "CohortRunner",
    "SessionFeatureStore",
    "CohortContext",
    "CohortResult",
    "CohortSpec",
    "CrossSessionAnalysis",
    "SessionRef",
    "ensure_default_analyses",
    "get_analysis",
    "register_cross_session",
    "registered_analysis_ids",
]
