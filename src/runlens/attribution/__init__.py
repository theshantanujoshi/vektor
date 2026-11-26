"""Deterministic performance-gap detectors and ranked attribution engine."""

from runlens.attribution.detectors import (
    FactorSignal,
    detect_deficit_onset,
    estimate_carryover_vs_intrinsic,
    extract_factor_scores,
)
from runlens.attribution.engine import attribute_performance_gaps

__all__ = [
    "FactorSignal",
    "attribute_performance_gaps",
    "detect_deficit_onset",
    "estimate_carryover_vs_intrinsic",
    "extract_factor_scores",
]
