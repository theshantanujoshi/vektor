"""Deterministic coaching composer with clean narrator seam (zero LLM math)."""

from vektor.coaching.composer import (
    CoachingReport,
    DeterministicCoachNarrator,
    NarratorBackend,
    TrainingDrill,
    compose_coaching_report,
)

__all__ = [
    "CoachingReport",
    "DeterministicCoachNarrator",
    "NarratorBackend",
    "TrainingDrill",
    "compose_coaching_report",
]
