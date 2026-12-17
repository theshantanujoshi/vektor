from vektor.core.schema import (
    CanonicalRun,
    DataSource,
    Provenance,
    RawObservation,
    RunContext,
    RunOutcome,
    Vec3,
)
from vektor.practice.fingerprint import compute_canonical_telemetry_sha256


def test_legacy_fingerprint_preserves_deletion_after_clock_and_result_fix():
    from vektor.practice.fingerprint import compute_legacy_canonical_telemetry_sha256

    provenance = Provenance(
        source=DataSource.GAME_TELEMETRY, adapter_id="test", adapter_version="1", confidence=1
    )
    observations = [
        RawObservation(
            obs_id=f"o{i}",
            run_id="renamed",
            seq=i,
            t_ms=t,
            pos=Vec3(x=0, y=0, z=i),
            vel=Vec3(x=0, y=0, z=20),
            speed_ms=20,
            extras={"ground_contact": True},
            provenance=provenance,
        )
        for i, t in enumerate((25, 500, 980))
    ]
    context = RunContext(
        game="trackmania",
        game_version="2026",
        platform="pc",
        category="race",
        ruleset="standard_no_tas",
        map_or_seed="UID",
    )
    legacy = CanonicalRun(
        run_id="renamed",
        player_id="p",
        context=context,
        observations=[o.model_copy(update={"t_ms": o.t_ms - 25}) for o in observations],
        outcome=RunOutcome(run_id="renamed", total_time_ms=955, completed=True, valid_run=True),
    )
    observations[-1] = observations[-1].model_copy(
        update={"extras": {**observations[-1].extras, "completed": True, "finish_time_ms": 1000}}
    )
    current = legacy.model_copy(update={"observations": observations})
    assert compute_canonical_telemetry_sha256(current) != compute_canonical_telemetry_sha256(legacy)
    assert compute_legacy_canonical_telemetry_sha256(current) == (
        compute_canonical_telemetry_sha256(legacy)
    )
