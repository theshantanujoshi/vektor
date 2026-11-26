"""Deterministic performance-gap detectors and ranked attribution engine."""

from vektor.attribution.detectors import (
    FactorSignal,
    detect_deficit_onset,
    estimate_carryover_vs_intrinsic,
    extract_factor_scores,
)
from vektor.attribution.engine import attribute_performance_gaps

__all__ = [
    "FactorSignal",
    "attribute_performance_gaps",
    "detect_deficit_onset",
    "estimate_carryover_vs_intrinsic",
    "extract_factor_scores",
]
