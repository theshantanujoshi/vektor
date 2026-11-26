"""Falsifiable hypothesis generation and empirical verification loop."""

from runlens.hypothesis.loop import (
    compute_empirical_noise_threshold,
    evaluate_hypothesis,
    generate_hypotheses,
)

__all__ = [
    "compute_empirical_noise_threshold",
    "evaluate_hypothesis",
    "generate_hypotheses",
]
