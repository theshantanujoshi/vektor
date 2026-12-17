"""Canonical telemetry fingerprinting and raw capture hashing for durable tombstones."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

from vektor.core.schema import CanonicalRun, Vec3


class DeletedRunTombstoneError(RuntimeError):
    """Raised when ingestion matches an active operator deletion tombstone."""

    def __init__(
        self,
        *,
        tombstone_id: str,
        run_id: str,
        comparability_key: str,
        matched_by: str,
        reason: str = "deleted_by_operator",
    ) -> None:
        self.tombstone_id = tombstone_id
        self.run_id = run_id
        self.comparability_key = comparability_key
        self.matched_by = matched_by
        self.reason = reason
        super().__init__(
            f"Run '{run_id}' blocked by deletion tombstone '{tombstone_id}' "
            f"(matched_by={matched_by}, comparability_key={comparability_key}, reason={reason})"
        )


def _normalize_value(value: Any) -> Any:
    """Normalize scalars, containers, booleans, and finite floats deterministically."""
    # Check bool strictly before int/float because bool subclasses int in Python.
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite float in canonical telemetry: {value!r}")
        rounded = float(round(value, 6))
        return 0.0 if rounded == 0.0 else rounded
    if isinstance(value, dict):
        return {
            str(k): _normalize_value(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_normalize_value(item) for item in value]
    raise TypeError(f"Unsupported value type in canonical telemetry: {type(value).__name__}")


def _normalize_vec3(vec: Vec3 | None) -> list[float] | None:
    if vec is None:
        return None
    return [
        _normalize_value(float(vec.x)),
        _normalize_value(float(vec.y)),
        _normalize_value(float(vec.z)),
    ]


def compute_canonical_telemetry_sha256(run: CanonicalRun) -> str:
    """Compute canonical observation-stream SHA-256 independent of format, run_id, or map."""
    observations_payload = [
        [
            int(obs.seq),
            int(obs.t_ms),
            _normalize_vec3(obs.pos),
            _normalize_vec3(obs.vel),
            _normalize_value(float(obs.speed_ms)),
            _normalize_vec3(obs.heading),
            _normalize_vec3(obs.up),
            _normalize_value(obs.inputs),
            _normalize_value(obs.extras),
        ]
        for obs in run.observations
    ]
    canonical = {
        "v": 1,
        "game": run.context.game.strip().lower(),
        "observations": observations_payload,
    }
    encoded = json.dumps(
        canonical,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compute_file_raw_sha256(path: Path) -> str:
    """Compute raw SHA-256 hex digest of a file on disk."""
    with Path(path).open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def compute_legacy_canonical_telemetry_sha256(run: CanonicalRun) -> str:
    """Deletion-only alias for imports made before official result preservation.

    Earlier importers rebased samples to zero and discarded result fields. Keep
    recognizing those tombstones across formats after the importer is corrected.
    This conservative alias never becomes a new run's identity or training digest.
    """
    origin = run.observations[0].t_ms if run.observations else 0
    observations = [
        observation.model_copy(
            update={
                "t_ms": observation.t_ms - origin,
                "extras": {
                    key: value
                    for key, value in observation.extras.items()
                    if key not in {"completed", "finish_time_ms"}
                },
            }
        )
        for observation in run.observations
    ]
    return compute_canonical_telemetry_sha256(run.model_copy(update={"observations": observations}))
