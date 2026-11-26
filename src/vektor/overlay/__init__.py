"""M2-C read-only overlay brief compiler, isolated prefs, and deterministic runtime mirror."""

from vektor.overlay.compiler import (
    SUPPORTED_LIVE_METRIC_KEYS,
    OverlayNoReferencesError,
    OverlayNotFoundError,
    OverlayValidationError,
    ResolvedOverlayContext,
    compile_overlay_brief,
    resolve_overlay_context,
)
from vektor.overlay.models import (
    OverlayBrief,
    OverlayCenterlinePoint,
    OverlayCueTarget,
    OverlayFeedbackFlash,
    OverlayFrameState,
    OverlayPredicateTarget,
    OverlaySegmentSummary,
)
from vektor.overlay.prefs import MapOverlayPin, OverlayPrefs, OverlayPrefsStore
from vektor.overlay.runtime import OverlayStateMachine, simulate_overlay_on_run

__all__ = [
    "MapOverlayPin",
    "OverlayBrief",
    "OverlayCenterlinePoint",
    "OverlayCueTarget",
    "OverlayFeedbackFlash",
    "OverlayFrameState",
    "OverlayNoReferencesError",
    "OverlayNotFoundError",
    "OverlayPredicateTarget",
    "OverlayPrefs",
    "OverlayPrefsStore",
    "OverlaySegmentSummary",
    "OverlayStateMachine",
    "OverlayValidationError",
    "ResolvedOverlayContext",
    "SUPPORTED_LIVE_METRIC_KEYS",
    "compile_overlay_brief",
    "resolve_overlay_context",
    "simulate_overlay_on_run",
]
