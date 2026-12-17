"""Trackmania (2020) GameAdapter translating Layer 1 observations into Layers 2-4."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from vektor.core.schema import (
    CanonicalRun,
    DataSource,
    InferredDecision,
    NormalizedEvent,
    Provenance,
    RawObservation,
    RunContext,
    RunOutcome,
)

if TYPE_CHECKING:
    from vektor.alignment.segments import TrackSegment
    from vektor.alignment.spatial import AlignedTrajectory


class TrackmaniaAdapter:
    """Normalizes Trackmania 60Hz vehicle telemetry into canonical events and 3 M1 decisions."""

    adapter_id = "trackmania_2020_telemetry"
    adapter_version = "0.1.0"
    supported_games = ("trackmania_2020", "trackmania")

    def ingest_file(
        self,
        path: Path,
        *,
        player_id: str,
        is_reference: bool = False,
        context_overrides: dict[str, Any] | None = None,
    ) -> CanonicalRun:
        """Load Openplanet JSONL or TMDojo telemetry file into a CanonicalRun."""
        from vektor.adapters.trackmania.ingest import load_telemetry_file

        ctx, observations = load_telemetry_file(
            path,
            is_reference=is_reference,
            context_overrides=context_overrides,
        )
        run_id = observations[0].run_id
        events = self.normalize_events(ctx, observations)
        decisions = self.infer_decisions(ctx, events, observations)
        respawns = sum(1 for e in events if e.event_type == "respawn")
        wall_hits = sum(1 for e in events if e.event_type == "wall_impact")
        total_ms = float(observations[-1].t_ms - observations[0].t_ms)
        final_evidence = observations[-1].extras
        completed = final_evidence.get("completed") is True
        if completed and "finish_time_ms" in final_evidence:
            total_ms = float(final_evidence["finish_time_ms"])
        return CanonicalRun(
            run_id=run_id,
            player_id=player_id,
            context=ctx,
            observations=observations,
            events=events,
            decisions=decisions,
            outcome=RunOutcome(
                run_id=run_id,
                total_time_ms=total_ms,
                completed=completed,
                respawn_count=respawns,
                valid_run=(completed and respawns == 0 and wall_hits == 0),
                segment_outcomes=[],
            ),
        )

    def normalize_events(
        self,
        context: RunContext,
        observations: list[RawObservation],
    ) -> list[NormalizedEvent]:
        """Extract deterministic Layer 2 events from raw 60Hz vehicle observations."""
        del context
        if len(observations) < 2:
            return []

        run_id = observations[0].run_id
        events: list[NormalizedEvent] = []
        ev_counter = 0

        def _prov(refs: list[str], note: str | None = None) -> Provenance:
            return Provenance(
                source=DataSource.DERIVED,
                adapter_id=self.adapter_id,
                adapter_version=self.adapter_version,
                confidence=0.98,
                evidence_refs=refs,
                note=note,
            )

        # Track contiguous boolean-state intervals cleanly without duplicating loop logic.
        def _collect_spans(
            predicate: list[bool],
            event_type: str,
            min_duration_ms: int = 30,
        ) -> None:
            nonlocal ev_counter
            start_i: int | None = None
            for idx, active in enumerate(predicate):
                if active and start_i is None:
                    start_i = idx
                elif not active and start_i is not None:
                    end_i = idx - 1
                    t0, t1 = observations[start_i].t_ms, observations[end_i].t_ms
                    if t1 - t0 >= min_duration_ms:
                        ev_counter += 1
                        events.append(
                            NormalizedEvent(
                                event_id=f"{run_id}_ev_{ev_counter:04d}",
                                run_id=run_id,
                                t_start_ms=t0,
                                t_end_ms=t1,
                                event_type=event_type,
                                attributes={"samples": end_i - start_i + 1},
                                provenance=_prov(
                                    [observations[start_i].obs_id, observations[end_i].obs_id]
                                ),
                            )
                        )
                    start_i = None
            if start_i is not None:
                end_i = len(predicate) - 1
                t0, t1 = observations[start_i].t_ms, observations[end_i].t_ms
                if t1 - t0 >= min_duration_ms:
                    ev_counter += 1
                    events.append(
                        NormalizedEvent(
                            event_id=f"{run_id}_ev_{ev_counter:04d}",
                            run_id=run_id,
                            t_start_ms=t0,
                            t_end_ms=t1,
                            event_type=event_type,
                            attributes={"samples": end_i - start_i + 1},
                            provenance=_prov(
                                [observations[start_i].obs_id, observations[end_i].obs_id]
                            ),
                        )
                    )

        brakes = [float(o.inputs.get("brake", 0.0)) > 0.1 for o in observations]
        throttles = [float(o.inputs.get("throttle", 0.0)) > 0.85 for o in observations]
        high_slips = [float(o.extras.get("mean_slip", 0.0)) > 0.35 for o in observations]
        airtimes = [not bool(o.extras.get("ground_contact", True)) for o in observations]

        _collect_spans(brakes, "brake_pulse", min_duration_ms=25)
        _collect_spans(throttles, "full_throttle_segment", min_duration_ms=50)
        _collect_spans(high_slips, "high_wheel_slip", min_duration_ms=40)
        _collect_spans(airtimes, "airtime", min_duration_ms=60)

        # Point/transition events: gear shift, surface change, respawn, wall impact.
        prev_gear = int(observations[0].extras.get("gear", 1))
        prev_surf = str(observations[0].extras.get("surface", "asphalt"))
        prev_steer_sign = 0

        for idx in range(1, len(observations)):
            prev_o = observations[idx - 1]
            cur_o = observations[idx]
            dt_s = max(0.005, (cur_o.t_ms - prev_o.t_ms) / 1000.0)

            cur_gear = int(cur_o.extras.get("gear", prev_gear))
            if cur_gear != prev_gear:
                ev_counter += 1
                events.append(
                    NormalizedEvent(
                        event_id=f"{run_id}_ev_{ev_counter:04d}",
                        run_id=run_id,
                        t_start_ms=cur_o.t_ms,
                        t_end_ms=cur_o.t_ms,
                        event_type="gear_shift",
                        attributes={"from_gear": prev_gear, "to_gear": cur_gear},
                        provenance=_prov([prev_o.obs_id, cur_o.obs_id]),
                    )
                )
            prev_gear = cur_gear

            cur_surf = str(cur_o.extras.get("surface", prev_surf))
            if cur_surf != prev_surf:
                ev_counter += 1
                events.append(
                    NormalizedEvent(
                        event_id=f"{run_id}_ev_{ev_counter:04d}",
                        run_id=run_id,
                        t_start_ms=cur_o.t_ms,
                        t_end_ms=cur_o.t_ms,
                        event_type="surface_transition",
                        attributes={"from_surface": prev_surf, "to_surface": cur_surf},
                        provenance=_prov([prev_o.obs_id, cur_o.obs_id]),
                    )
                )
            prev_surf = cur_surf

            steer = float(cur_o.inputs.get("steer", 0.0))
            if abs(steer) > 0.12:
                sign = 1 if steer > 0 else -1
                if prev_steer_sign != 0 and sign != prev_steer_sign:
                    ev_counter += 1
                    events.append(
                        NormalizedEvent(
                            event_id=f"{run_id}_ev_{ev_counter:04d}",
                            run_id=run_id,
                            t_start_ms=cur_o.t_ms,
                            t_end_ms=cur_o.t_ms,
                            event_type="steer_reversal",
                            attributes={"steer": steer},
                            provenance=_prov([prev_o.obs_id, cur_o.obs_id]),
                        )
                    )
                prev_steer_sign = sign

            # Respawn detection: explicit flag or teleport discontinuity.
            dx = cur_o.pos.x - prev_o.pos.x
            dy = cur_o.pos.y - prev_o.pos.y
            dz = cur_o.pos.z - prev_o.pos.z
            jump_m = float(np.sqrt(dx * dx + dy * dy + dz * dz))
            max_phys_m = max(14.0, max(prev_o.speed_ms, cur_o.speed_ms) * dt_s * 3.5)
            is_respawn = bool(cur_o.extras.get("respawn", False)) or (jump_m > max_phys_m)
            if is_respawn:
                ev_counter += 1
                events.append(
                    NormalizedEvent(
                        event_id=f"{run_id}_ev_{ev_counter:04d}",
                        run_id=run_id,
                        t_start_ms=prev_o.t_ms,
                        t_end_ms=cur_o.t_ms,
                        event_type="respawn",
                        attributes={"jump_distance_m": round(jump_m, 2)},
                        provenance=_prov([prev_o.obs_id, cur_o.obs_id]),
                    )
                )
                continue

            # Wall impact: abrupt deceleration spike (unbraked moderate hit or extreme wall slam).
            decel = (cur_o.speed_ms - prev_o.speed_ms) / dt_s
            brake_val = float(cur_o.inputs.get("brake", 0.0))
            if decel < -75.0 or (decel < -38.0 and brake_val <= 0.1):
                ev_counter += 1
                events.append(
                    NormalizedEvent(
                        event_id=f"{run_id}_ev_{ev_counter:04d}",
                        run_id=run_id,
                        t_start_ms=prev_o.t_ms,
                        t_end_ms=cur_o.t_ms,
                        event_type="wall_impact",
                        attributes={"decel_mps2": round(float(decel), 2)},
                        provenance=_prov([prev_o.obs_id, cur_o.obs_id]),
                    )
                )

        events.sort(key=lambda e: (e.t_start_ms, e.t_end_ms))
        return events

    def infer_decisions(
        self,
        context: RunContext,
        events: list[NormalizedEvent],
        observations: list[RawObservation],
        *,
        aligned: AlignedTrajectory | None = None,
        segments: list[TrackSegment] | None = None,
    ) -> list[InferredDecision]:
        """Infer lean M1 Layer 3 decisions (braking_decision, line_decision, throttle_decision)."""
        del context
        if not observations or aligned is None or not segments:
            return []

        run_id = observations[0].run_id
        decisions: list[InferredDecision] = []
        dec_idx = 0

        for seg in segments:
            mask = (aligned.s_grid_m >= seg.s_start_m - 1e-6) & (
                aligned.s_grid_m <= seg.s_end_m + 1e-6
            )
            indices = np.where(mask)[0]
            if len(indices) == 0:
                continue
            i0, i1 = int(indices[0]), int(indices[-1])
            t0, t1 = int(aligned.t_ms[i0]), int(aligned.t_ms[i1])
            seg_obs = [o for o in observations if t0 <= o.t_ms <= t1]
            if len(seg_obs) < 2:
                continue

            seg_events = [
                e.event_id
                for e in events
                if not (e.t_end_ms < t0 or e.t_start_ms > t1)
            ]
            dts = np.diff([o.t_ms for o in seg_obs])
            dts = np.append(dts, float(np.median(dts)))

            brakes = np.array([float(o.inputs.get("brake", 0.0)) for o in seg_obs])
            steers = np.array([float(o.inputs.get("steer", 0.0)) for o in seg_obs])
            throttles = np.array([float(o.inputs.get("throttle", 0.0)) for o in seg_obs])

            brake_dur_ms = float(np.sum(dts[brakes > 0.1]))
            brake_overlap_ms = float(np.sum(dts[(brakes > 0.1) & (np.abs(steers) > 0.25)]))
            throttle_ratio = float(np.sum(dts[throttles > 0.85]) / max(1.0, float(np.sum(dts))))
            mean_signed_lat = float(np.mean(aligned.lateral_offset_vs_line_m[i0 : i1 + 1]))

            # 1. braking_decision (only when braking occurred in segment)
            if brake_dur_ms > 30.0:
                dec_idx += 1
                is_over = brake_overlap_ms > 180.0
                conf = float(np.clip(0.70 + abs(brake_overlap_ms - 180.0) / 500.0, 0.65, 0.94))
                decisions.append(
                    InferredDecision(
                        decision_id=f"{run_id}_dec_{dec_idx:04d}",
                        run_id=run_id,
                        segment_id=seg.segment_id,
                        t_start_ms=t0,
                        t_end_ms=t1,
                        s_start_m=seg.s_start_m,
                        s_end_m=seg.s_end_m,
                        decision_type="braking_decision",
                        label="over_braking" if is_over else "clean_braking",
                        parameters={
                            "brake_duration_ms": round(brake_dur_ms, 1),
                            "brake_overlap_ms": round(brake_overlap_ms, 1),
                        },
                        provenance=Provenance(
                            source=DataSource.INFERRED,
                            adapter_id=self.adapter_id,
                            adapter_version=self.adapter_version,
                            confidence=conf,
                            evidence_refs=seg_events[:6] or [seg_obs[0].obs_id],
                        ),
                    )
                )

            # 2. line_decision (oriented relative to corner turn direction)
            dec_idx += 1
            if seg.turn_direction == "left":
                inward_lat = mean_signed_lat
                line_label = (
                    "inside_line"
                    if inward_lat >= 1.0
                    else ("outside_wide_line" if inward_lat <= -1.0 else "nominal_line")
                )
            elif seg.turn_direction == "right":
                inward_lat = -mean_signed_lat
                line_label = (
                    "inside_line"
                    if inward_lat >= 1.0
                    else ("outside_wide_line" if inward_lat <= -1.0 else "nominal_line")
                )
            else:
                line_label = "outside_wide_line" if abs(mean_signed_lat) >= 1.5 else "nominal_line"
            line_conf = float(np.clip(0.78 - aligned.alignment_rms_error_m * 0.02, 0.55, 0.92))
            decisions.append(
                InferredDecision(
                    decision_id=f"{run_id}_dec_{dec_idx:04d}",
                    run_id=run_id,
                    segment_id=seg.segment_id,
                    t_start_ms=t0,
                    t_end_ms=t1,
                    s_start_m=seg.s_start_m,
                    s_end_m=seg.s_end_m,
                    decision_type="line_decision",
                    label=line_label,
                    parameters={"mean_signed_lateral_offset_m": round(mean_signed_lat, 3)},
                    provenance=Provenance(
                        source=DataSource.INFERRED,
                        adapter_id=self.adapter_id,
                        adapter_version=self.adapter_version,
                        confidence=line_conf,
                        evidence_refs=[seg_obs[0].obs_id, seg_obs[-1].obs_id],
                    ),
                )
            )

            # 3. throttle_decision
            dec_idx += 1
            is_hesitant = throttle_ratio < (0.90 if seg.kind == "straight" else 0.72)
            thr_conf = float(np.clip(0.75 + abs(throttle_ratio - 0.85) * 0.5, 0.65, 0.94))
            decisions.append(
                InferredDecision(
                    decision_id=f"{run_id}_dec_{dec_idx:04d}",
                    run_id=run_id,
                    segment_id=seg.segment_id,
                    t_start_ms=t0,
                    t_end_ms=t1,
                    s_start_m=seg.s_start_m,
                    s_end_m=seg.s_end_m,
                    decision_type="throttle_decision",
                    label="hesitant_lift" if is_hesitant else "committed_throttle",
                    parameters={"throttle_ratio": round(throttle_ratio, 3)},
                    provenance=Provenance(
                        source=DataSource.INFERRED,
                        adapter_id=self.adapter_id,
                        adapter_version=self.adapter_version,
                        confidence=thr_conf,
                        evidence_refs=seg_events[:6] or [seg_obs[0].obs_id],
                    ),
                )
            )

        return decisions
