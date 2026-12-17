"""Real-format Trackmania (2020) telemetry loaders for Openplanet JSONL, TMDojo, and TMTAS."""

from __future__ import annotations

import csv
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np

from vektor.core.schema import (
    DataSource,
    Provenance,
    PublicSourcePolicy,
    RawObservation,
    RunContext,
    Vec3,
)

_NO_CONTACT_SURFACES = {"", "none", "air", "empty", "-1", "unknown"}


def _normalize_surface(raw: Any) -> tuple[str, bool]:
    """Map Trackmania EPlugSurfaceMaterialId labels or ints into canonical surface & contact."""
    if raw is None:
        return "air", False
    text = str(raw).strip().lower()
    if text in _NO_CONTACT_SURFACES:
        return "air", False
    if "dirt" in text:
        return "dirt", True
    if "grass" in text or "green" in text:
        return "grass", True
    if "ice" in text or "snow" in text or "bobsleigh" in text:
        return "ice", True
    if "plastic" in text:
        return "plastic", True
    if "wood" in text:
        return "wood", True
    if "turbo" in text:
        return "turbo", True
    if any(tok in text for tok in ("asphalt", "concrete", "pavement", "tech", "road")):
        return "asphalt", True
    try:
        return ("air", False) if int(text) < 0 else ("asphalt", True)
    except ValueError:
        return text, True


def _to_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    return float(val)


def _to_bool(val: Any, default: bool = False) -> bool:
    if isinstance(val, bool):
        return val
    if val is None or val == "":
        return default
    if isinstance(val, (int, float)):
        return bool(val)
    text = str(val).strip().lower()
    if text in {"true", "1", "yes", "y"}:
        return True
    if text in {"false", "0", "no", "n"}:
        return False
    return default


def _extract_vec3(
    row: Mapping[str, Any],
    nested_keys: tuple[str, ...],
    flat_prefixes: tuple[str, ...],
    *,
    required: bool = False,
) -> Vec3 | None:
    """Extract a 3D vector from list, dict, dotted, or underscored record columns."""
    for key in nested_keys:
        if key not in row or row[key] is None:
            continue
        val = row[key]
        if isinstance(val, (list, tuple)) and len(val) >= 3:
            return Vec3(x=float(val[0]), y=float(val[1]), z=float(val[2]))
        if isinstance(val, Mapping) and all(axis in val for axis in ("x", "y", "z")):
            return Vec3(x=float(val["x"]), y=float(val["y"]), z=float(val["z"]))

    for prefix in flat_prefixes:
        for sep in (".", "_", ""):
            kx = f"{prefix}{sep}x" if prefix else "x"
            ky = f"{prefix}{sep}y" if prefix else "y"
            kz = f"{prefix}{sep}z" if prefix else "z"
            if kx in row and ky in row and kz in row:
                return Vec3(x=_to_float(row[kx]), y=_to_float(row[ky]), z=_to_float(row[kz]))

    if required:
        raise ValueError(f"Missing 3D vector field (expected one of {nested_keys})")
    return None


def _decode_inputs(row: Mapping[str, Any]) -> dict[str, float]:
    """Decode steering, throttle, and brake from Openplanet or TMDojo packed inputs."""
    src = row.get("inputs") if isinstance(row.get("inputs"), Mapping) else row
    steer = 0.0
    for key in ("steer", "inputSteer", "InputSteer", "input_steer"):
        if key in src and src[key] != "":
            steer = float(np.clip(_to_float(src[key]), -1.0, 1.0))
            break

    throttle: float | None = None
    for key in ("throttle", "gas", "InputGasPedal", "input_gas"):
        if key in src and src[key] != "":
            throttle = float(np.clip(_to_float(src[key]), 0.0, 1.0))
            break

    brake: float | None = None
    for key in ("brake", "InputBrakePedal", "input_brake"):
        if key in src and src[key] != "":
            brake = float(np.clip(_to_float(src[key]), 0.0, 1.0))
            break

    if throttle is None or brake is None:
        gb_raw = src.get("gasAndBrake", src.get("gas_and_brake"))
        if gb_raw is not None and gb_raw != "":
            gb_val = int(float(gb_raw))
            if gb_val == -1:
                dec_thr, dec_brk = 0.0, 1.0
            else:
                dec_thr = 1.0 if (gb_val & 1) else 0.0
                dec_brk = 1.0 if (gb_val & 2) else 0.0
            throttle = dec_thr if throttle is None else throttle
            brake = dec_brk if brake is None else brake

    return {
        "steer": steer,
        "throttle": throttle if throttle is not None else 0.0,
        "brake": brake if brake is not None else 0.0,
    }


def _extract_wheel_state(row: Mapping[str, Any]) -> tuple[str, bool, float]:
    """Aggregate surface material, ground contact, and mean wheel slip across 4 wheels."""
    wheel_mat_keys = (
        "fl_surface",
        "fr_surface",
        "rl_surface",
        "rr_surface",
        "fLGroundContactMaterial",
        "fRGroundContactMaterial",
        "rLGroundContactMaterial",
        "rRGroundContactMaterial",
    )
    surfaces: list[str] = []
    contacts: list[bool] = []
    for k in wheel_mat_keys:
        if k in row and row[k] not in (None, ""):
            surf, contact = _normalize_surface(row[k])
            surfaces.append(surf)
            contacts.append(contact)

    if "surface" in row and row["surface"] not in (None, ""):
        surf, contact = _normalize_surface(row["surface"])
        surface = surf
        inferred_contact = contact
    elif surfaces:
        grounded_surfs = [s for s, c in zip(surfaces, contacts, strict=True) if c]
        surface = grounded_surfs[0] if grounded_surfs else "air"
        inferred_contact = any(contacts)
    else:
        surface = "asphalt"
        inferred_contact = True

    if "ground_contact" in row:
        ground_contact = _to_bool(row["ground_contact"], inferred_contact)
    elif "is_ground_contact" in row:
        ground_contact = _to_bool(row["is_ground_contact"], inferred_contact)
    else:
        ground_contact = inferred_contact

    if "mean_slip" in row and row["mean_slip"] not in (None, ""):
        mean_slip = max(0.0, _to_float(row["mean_slip"]))
    else:
        slip_keys = (
            "fl_slip",
            "fr_slip",
            "rl_slip",
            "rr_slip",
            "fLSlipCoef",
            "fRSlipCoef",
            "rLSlipCoef",
            "rRSlipCoef",
        )
        slips = [max(0.0, _to_float(row[k])) for k in slip_keys if k in row and row[k] != ""]
        mean_slip = float(np.mean(slips)) if slips else 0.0

    return surface, ground_contact, mean_slip


def _extract_raw_time_ms(row: Mapping[str, Any], seq: int) -> int:
    for key in ("t_ms", "race_time_ms", "currentRaceTime", "time_ms"):
        if key in row and row[key] not in (None, ""):
            return int(round(float(row[key])))
    if "t_s" in row and row["t_s"] not in (None, ""):
        return int(round(float(row["t_s"]) * 1000.0))
    return int(round(seq * (1000.0 / 60.0)))


def _build_context(
    meta: Mapping[str, Any],
    *,
    default_mod_state: str,
    is_reference: bool,
    context_overrides: Mapping[str, Any] | None,
    fallback_map_id: str,
) -> tuple[RunContext, str, DataSource]:
    is_tas = _to_bool(meta.get("is_tas", meta.get("isTas")), False)
    source_tag = str(meta.get("source", "")).lower()
    origin_url = meta.get("origin_url") or meta.get("originUrl")
    if "tmtas" in source_tag or (origin_url and "tmtas" in str(origin_url).lower()):
        is_tas = True

    ruleset = str(meta.get("ruleset") or ("tas" if is_tas else "standard_no_tas"))
    if is_tas:
        ruleset = "tas"

    policy: PublicSourcePolicy | None = None
    data_source = (
        DataSource.GAME_TELEMETRY if default_mod_state == "openplanet" else DataSource.REPLAY_FILE
    )
    if origin_url:
        policy = PublicSourcePolicy(
            origin_url=str(origin_url),
            license_name=str(meta.get("license_name", "public_community_benchmark")),
            allowed_uses=["benchmark_comparison"],
            ml_training_allowed=False,
        )
        data_source = DataSource.PUBLIC_API

    map_uid = str(
        meta.get("map_or_seed")
        or meta.get("map_uid")
        or meta.get("mapUid")
        or meta.get("track_uid")
        or fallback_map_id
    )
    run_id = str(meta.get("run_id") or meta.get("runId") or fallback_map_id)

    ctx = RunContext(
        game=str(meta.get("game", "trackmania_2020")),
        game_version=str(meta.get("game_version") or meta.get("gameVersion") or "2026.1"),
        platform=str(meta.get("platform", "pc_windows")),
        category=str(meta.get("category", "solo_time_trial")),
        ruleset=ruleset,
        map_or_seed=map_uid,
        map_name=meta.get("map_name") or meta.get("mapName"),
        difficulty=meta.get("difficulty"),
        mod_state=str(meta.get("mod_state", default_mod_state)),
        patch=meta.get("patch"),
        timing_method=str(meta.get("timing_method", "igt_race_ms")),
        is_reference=is_reference,
        source_license=policy.license_name if policy else meta.get("source_license"),
        public_policy=policy,
    )
    if context_overrides:
        ctx = ctx.model_copy(update=dict(context_overrides))
    return ctx, run_id, data_source


def _records_to_observations(
    records: list[Mapping[str, Any]],
    *,
    run_id: str,
    adapter_id: str,
    data_source: DataSource,
    metadata: Mapping[str, Any] | None = None,
) -> list[RawObservation]:
    if len(records) < 2:
        raise ValueError("Telemetry file must contain at least 2 observation samples")

    raw_times = [_extract_raw_time_ms(row, i) for i, row in enumerate(records)]
    # Drop countdown pre-start frames (< 0 ms) when post-start frames exist.
    non_neg_indices = [i for i, t in enumerate(raw_times) if t >= 0]
    if len(non_neg_indices) < 2:
        raise ValueError("Telemetry must contain at least 2 nonnegative race-clock samples")
    if len(non_neg_indices) < len(raw_times):
        records = [records[i] for i in non_neg_indices]
        raw_times = [raw_times[i] for i in non_neg_indices]

    prov = Provenance(
        source=data_source,
        adapter_id=adapter_id,
        adapter_version="0.1.0",
        confidence=0.98 if data_source == DataSource.GAME_TELEMETRY else 0.96,
    )

    observations: list[RawObservation] = []
    prev_t_ms = 0
    for seq, (row, raw_t) in enumerate(zip(records, raw_times, strict=True)):
        pos = _extract_vec3(row, ("pos", "position"), ("position", "pos", ""), required=True)
        assert pos is not None
        vel = _extract_vec3(
            row, ("vel", "velocity", "world_vel", "WorldVel"), ("velocity", "vel", "v")
        )
        if vel is None:
            vel = Vec3(x=0.0, y=0.0, z=0.0)

        if "speed_ms" in row and row["speed_ms"] != "":
            speed_ms = abs(_to_float(row["speed_ms"]))
        elif "speed" in row and row["speed"] != "":
            speed_ms = abs(_to_float(row["speed"]))
        elif "speed_kmh" in row and row["speed_kmh"] != "":
            speed_ms = abs(_to_float(row["speed_kmh"])) / 3.6
        else:
            speed_ms = float(np.sqrt(vel.x**2 + vel.y**2 + vel.z**2))

        heading = _extract_vec3(row, ("heading", "dir"), ("dir", "heading"))
        up = _extract_vec3(row, ("up",), ("up",))
        inputs = _decode_inputs(row)
        surface, ground_contact, mean_slip = _extract_wheel_state(row)

        gear_raw = row.get("gear", row.get("engineCurGear", row.get("CurGear", 1)))
        gear = max(0, int(round(_to_float(gear_raw, 1.0))))
        rpm = max(0.0, _to_float(row.get("rpm", row.get("engineRpm", 0.0))))
        respawn = _to_bool(row.get("respawn", False))

        # These formats carry lap-relative game time. A mid-lap attachment is
        # not lap time zero; retain its real offset from GO.
        t_ms = max(prev_t_ms, raw_t)
        prev_t_ms = t_ms

        extras: dict[str, float | int | str | bool] = {
            "gear": gear,
            "mean_slip": mean_slip,
            "surface": surface,
            "ground_contact": ground_contact,
            "rpm": rpm,
        }
        if respawn:
            extras["respawn"] = True

        observations.append(
            RawObservation(
                obs_id=str(row.get("obs_id") or f"{run_id}_obs_{seq:05d}"),
                run_id=run_id,
                seq=seq,
                t_ms=t_ms,
                pos=pos,
                vel=vel,
                speed_ms=speed_ms,
                heading=heading,
                up=up,
                inputs=inputs,
                extras=extras,
                provenance=prov,
            )
        )
    # Finish evidence is independent of sampling: do not append a synthetic
    # position at the official finish or substitute a post-finish frame clock.
    # Metadata (including a closing footer) is authoritative over legacy rows.
    evidence = dict(records[-1])
    if isinstance(evidence.get("extras"), Mapping):
        evidence.update(evidence["extras"])
    evidence.update(metadata or {})
    final_extras = observations[-1].extras
    if "completed" in evidence:
        final_extras["completed"] = _to_bool(evidence["completed"])
    if "finish_time_ms" in evidence and final_extras.get("completed") is True:
        value = evidence["finish_time_ms"]
        try:
            finish_ms = int(value)
            if (
                not isinstance(value, bool)
                and float(value) == finish_ms
                and 0 <= finish_ms < 2147483647
            ):
                final_extras["finish_time_ms"] = finish_ms
        except (TypeError, ValueError, OverflowError):
            pass
    return observations


def load_openplanet_jsonl(
    path: Path,
    *,
    is_reference: bool = False,
    context_overrides: dict[str, Any] | None = None,
) -> tuple[RunContext, list[RawObservation]]:
    """Load an Openplanet vektor JSONL capture (live play or spectated ghost)."""
    meta: dict[str, Any] = {}
    records: list[dict[str, Any]] = []

    with path.open("r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line:
                continue
            obj = json.loads(line)
            if not isinstance(obj, dict):
                continue
            if obj.get("type") == "metadata":
                meta.update(obj)
            else:
                records.append(obj)

    if not meta and records:
        first = records[0]
        for key in ("run_id", "map_uid", "map_or_seed", "map_name", "ruleset", "game_version"):
            if key in first:
                meta[key] = first[key]

    ctx, run_id, source = _build_context(
        meta,
        default_mod_state="openplanet",
        is_reference=is_reference,
        context_overrides=context_overrides,
        fallback_map_id=path.stem,
    )
    observations = _records_to_observations(
        records,
        run_id=run_id,
        adapter_id="trackmania_2020_openplanet",
        data_source=source,
        metadata=meta,
    )
    return ctx, observations


def load_tmdojo_telemetry(
    path: Path,
    *,
    is_reference: bool = False,
    context_overrides: dict[str, Any] | None = None,
) -> tuple[RunContext, list[RawObservation]]:
    """Load TMDojo 23-field CSceneVehicleVisState CSV/JSON or tmtas.exchange JSON."""
    suffix = path.suffix.lower()
    meta: dict[str, Any] = {}
    records: list[dict[str, Any]] = []

    if suffix == ".csv":
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            records = [dict(row) for row in reader]
    else:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, list):
            records = [r for r in payload if isinstance(r, dict)]
            if records:
                first = records[0]
                if (
                    any(k in first for k in ("ReplayId", "ReplayID", "TrackId", "TrackID"))
                    and not any(k in first for k in ("pos", "position", "position.x", "pos_x", "x"))
                ):
                    raise ValueError(
                        f"{path} contains replay summary metadata without telemetry samples"
                    )
                for key in (
                    "run_id",
                    "runId",
                    "map_uid",
                    "mapUid",
                    "map_or_seed",
                    "map_name",
                    "ruleset",
                    "game_version",
                    "origin_url",
                ):
                    if key in first:
                        meta[key] = first[key]
        elif isinstance(payload, dict):
            meta = {k: v for k, v in payload.items() if k not in ("samples", "frames", "telemetry")}
            raw_list = payload.get("samples") or payload.get("frames") or payload.get("telemetry")
            if isinstance(raw_list, list):
                records = [r for r in raw_list if isinstance(r, dict)]
        else:
            raise ValueError(f"Unsupported TMDojo JSON root type in {path}")

    ctx, run_id, source = _build_context(
        meta,
        default_mod_state="tmdojo",
        is_reference=is_reference,
        context_overrides=context_overrides,
        fallback_map_id=path.stem,
    )
    observations = _records_to_observations(
        records,
        run_id=run_id,
        adapter_id="trackmania_2020_tmdojo",
        data_source=source,
        metadata=meta,
    )
    return ctx, observations


def load_telemetry_file(
    path: Path,
    *,
    is_reference: bool = False,
    context_overrides: dict[str, Any] | None = None,
) -> tuple[RunContext, list[RawObservation]]:
    """Dispatch telemetry ingestion across Openplanet JSONL, TMDojo CSV/JSON, and TMTAS JSON."""
    suffix = path.suffix.lower()
    if suffix in {".jsonl", ".ndjson"}:
        return load_openplanet_jsonl(
            path, is_reference=is_reference, context_overrides=context_overrides
        )
    if suffix == ".csv":
        return load_tmdojo_telemetry(
            path, is_reference=is_reference, context_overrides=context_overrides
        )
    if suffix == ".json":
        text = path.read_text(encoding="utf-8").strip()
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            return load_openplanet_jsonl(
                path, is_reference=is_reference, context_overrides=context_overrides
            )
        if isinstance(payload, dict) and str(payload.get("source", "")).lower() == "openplanet":
            meta = {k: v for k, v in payload.items() if k not in ("samples", "frames")}
            rows = payload.get("frames") or payload.get("samples") or []
            ctx, run_id, source = _build_context(
                meta,
                default_mod_state="openplanet",
                is_reference=is_reference,
                context_overrides=context_overrides,
                fallback_map_id=path.stem,
            )
            obs = _records_to_observations(
                rows,
                run_id=run_id,
                adapter_id="trackmania_2020_openplanet",
                data_source=source,
                metadata=meta,
            )
            return ctx, obs
        return load_tmdojo_telemetry(
            path, is_reference=is_reference, context_overrides=context_overrides
        )
    raise ValueError(f"Unsupported telemetry file format '{path.suffix}' for {path}")
