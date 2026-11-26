"""Unit tests for the 5-layer canonical schema and provenance invariants."""

import pytest
from pydantic import ValidationError

from runlens.core.schema import (
    AttributionFactor,
    BehaviorPredicate,
    DataSource,
    InferredDecision,
    NormalizedEvent,
    PerformanceAttribution,
    Provenance,
    RunContext,
)


def _prov(source: DataSource = DataSource.GAME_TELEMETRY, conf: float = 0.99) -> Provenance:
    return Provenance(
        source=source,
        adapter_id="test_adapter",
        adapter_version="0.1.0",
        confidence=conf,
    )


def test_comparability_key_isolates_incompatible_runs() -> None:
    base = RunContext(
        game="trackmania_2020",
        game_version="2026.1",
        platform="pc_windows",
        category="solo_time_trial",
        ruleset="standard_no_tas",
        map_or_seed="tm_map_001",
        patch="2026-01",
    )
    same_context = base.model_copy(update={"game_version": "2026.2", "is_reference": True})
    diff_ruleset = base.model_copy(update={"ruleset": "tas"})
    diff_patch = base.model_copy(update={"patch": "2026-06"})
    diff_map = base.model_copy(update={"map_or_seed": "tm_map_002"})

    assert base.comparability_key() == same_context.comparability_key()
    assert base.comparability_key() != diff_ruleset.comparability_key()
    assert base.comparability_key() != diff_patch.comparability_key()
    assert base.comparability_key() != diff_map.comparability_key()


def test_provenance_rejects_invalid_confidence_and_enforces_inferred_decision() -> None:
    with pytest.raises(ValidationError):
        Provenance(
            source=DataSource.INFERRED,
            adapter_id="a",
            adapter_version="0.1.0",
            confidence=1.2,
        )

    with pytest.raises(ValidationError):
        InferredDecision(
            decision_id="d1",
            run_id="r1",
            segment_id="seg_01",
            t_start_ms=100,
            t_end_ms=200,
            s_start_m=10.0,
            s_end_m=20.0,
            decision_type="braking_decision",
            label="over_braking",
            provenance=_prov(DataSource.GAME_TELEMETRY, 0.99),
        )


def test_attribution_bounds_and_event_time_validators() -> None:
    with pytest.raises(ValidationError):
        PerformanceAttribution(
            attribution_id="att1",
            target_run_id="r1",
            reference_run_ids=["ref1"],
            comparability_key="abc123",
            segment_id="seg_02",
            rank=1,
            support_label="most_supported_explanation",
            deficit_ms_low=300.0,
            deficit_ms_median=200.0,
            deficit_ms_high=400.0,
            onset_s_m=150.0,
            onset_offset_before_segment_m=20.0,
            primary_factor=AttributionFactor.BRAKING_PROFILE,
            sample_size_refs=1,
            explanation_summary="Most supported explanation",
            provenance=_prov(DataSource.INFERRED, 0.72),
        )

    with pytest.raises(ValidationError):
        NormalizedEvent(
            event_id="e1",
            run_id="r1",
            t_start_ms=500,
            t_end_ms=400,
            event_type="brake_pulse",
            provenance=_prov(),
        )


def test_behavior_predicate_operators() -> None:
    le_pred = BehaviorPredicate(
        metric_key="brake_overlap_ms",
        operator="le",
        target_low=120.0,
        baseline_value=320.0,
        unit="ms",
    )
    ge_pred = BehaviorPredicate(
        metric_key="exit_speed_kmh",
        operator="ge",
        target_low=200.0,
        baseline_value=185.0,
        unit="km/h",
    )
    between_pred = BehaviorPredicate(
        metric_key="apex_abs_lateral_offset_m",
        operator="between",
        target_low=0.0,
        target_high=1.2,
        baseline_value=2.8,
        unit="m",
    )

    assert le_pred.is_satisfied(110.0)
    assert not le_pred.is_satisfied(150.0)
    assert ge_pred.is_satisfied(205.0)
    assert not ge_pred.is_satisfied(195.0)
    assert between_pred.is_satisfied(0.9)
    assert not between_pred.is_satisfied(1.5)
