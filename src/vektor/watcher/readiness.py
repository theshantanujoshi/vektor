"""Pure watcher-side telemetry readiness probe, syntax gate, and metadata role classifier."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vektor.watcher.db import WatchRole

SUPPORTED_TELEMETRY_EXTENSIONS = frozenset({".jsonl", ".ndjson", ".csv", ".json"})


class TransientReadinessError(Exception):
    """Temporary read/lock/settling condition that should be retried with backoff."""


class IgnoredCaptureError(Exception):
    """Syntactically valid capture that was aborted cleanly with <2 observation samples."""


class PermanentCaptureError(Exception):
    """Structurally corrupt, empty, or non-telemetry artifact that cannot be ingested."""


@dataclass(frozen=True)
class TelemetryProbeResult:
    """Validated file fingerprint and metadata classification before M1 ingestion."""

    content_sha256: str
    file_size: int
    mtime_ns: int
    candidate_run_id: str
    player_id: str
    is_reference: bool


def _to_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if val is None or val == "":
        return False
    if isinstance(val, (int, float)):
        return bool(val)
    return str(val).strip().lower() in {"true", "1", "yes", "y"}


def _has_vector_hint(row: dict[str, Any]) -> bool:
    if any(k in row for k in ("pos", "position")):
        return True
    for prefix in ("position", "pos", ""):
        for sep in (".", "_", ""):
            kx = f"{prefix}{sep}x" if prefix else "x"
            ky = f"{prefix}{sep}y" if prefix else "y"
            kz = f"{prefix}{sep}z" if prefix else "z"
            if kx in row and ky in row and kz in row:
                return True
    return False


def _read_raw_bytes(path: Path) -> tuple[bytes, int, int]:
    try:
        st = path.stat()
        with path.open("rb") as fh:
            raw = fh.read()
        return raw, int(st.st_size), int(st.st_mtime_ns)
    except (PermissionError, OSError) as exc:
        raise TransientReadinessError(f"Transient read failure for {path.name}: {exc}") from exc


def _resolve_role_and_ids(
    meta: dict[str, Any], *, role: WatchRole, fallback_stem: str
) -> tuple[str, str, bool]:
    candidate_run_id = str(meta.get("run_id") or meta.get("runId") or fallback_stem)
    raw_player = str(meta.get("player_id") or meta.get("playerId") or "").strip()
    is_ghost = _to_bool(meta.get("is_spectated_ghost")) or raw_player.lower() == "spectated_ghost"

    if role == "reference":
        is_reference = True
    elif role == "player":
        is_reference = False
    else:
        is_reference = is_ghost

    player_id = raw_player or ("spectated_ghost" if is_ghost else "local_player")
    return candidate_run_id, player_id, is_reference


def probe_telemetry_file(
    path: Path,
    *,
    role: WatchRole,
    partial_retry_budget_left: bool = True,
) -> TelemetryProbeResult:
    """Validate file syntax, classify <2-sample captures deterministically, and hash content."""
    raw, size, mtime_ns = _read_raw_bytes(path)
    if size == 0 or not raw:
        raise PermanentCaptureError("Empty telemetry file (0 bytes)")

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PermanentCaptureError(f"Non-UTF-8 telemetry file: {exc}") from exc

    suffix = path.suffix.lower()
    meta: dict[str, Any] = {}

    if suffix in (".jsonl", ".ndjson"):
        if not text.endswith(("\n", "\r")) and partial_retry_budget_left:
            # Missing trailing newline may indicate Openplanet is still writing the line.
            last_line = text.splitlines()[-1].strip() if text.splitlines() else ""
            if last_line:
                try:
                    json.loads(last_line)
                except json.JSONDecodeError as exc:
                    raise TransientReadinessError(
                        f"Incomplete trailing JSONL line during write: {exc}"
                    ) from exc

        meta_rows: list[dict[str, Any]] = []
        sample_rows: list[dict[str, Any]] = []
        non_empty = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if not non_empty:
            raise PermanentCaptureError("Telemetry file contains only whitespace")

        for idx, line in enumerate(non_empty, start=1):
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                raise PermanentCaptureError(f"Malformed JSONL on line {idx}: {exc}") from exc
            if not isinstance(obj, dict):
                raise PermanentCaptureError(
                    f"Malformed JSONL on line {idx}: expected JSON object"
                )
            if obj.get("type") == "metadata":
                meta_rows.append(obj)
                meta.update(obj)
            else:
                sample_rows.append(obj)

        if not meta_rows and sample_rows:
            first = sample_rows[0]
            for key in ("run_id", "runId", "player_id", "playerId", "is_spectated_ghost"):
                if key in first:
                    meta[key] = first[key]

        if len(sample_rows) < 2:
            # Classify strictly: only syntactically valid telemetry (<2 valid samples) is 'ignored'.
            for srow in sample_rows:
                if not _has_vector_hint(srow):
                    raise PermanentCaptureError(
                        "Invalid telemetry object without position vector fields"
                    )
            has_valid_header = bool(
                meta_rows and any(k in meta for k in ("run_id", "runId", "map_uid", "map_or_seed"))
            )
            has_valid_single_sample = len(sample_rows) == 1 and _has_vector_hint(sample_rows[0])
            if has_valid_header or has_valid_single_sample:
                raise IgnoredCaptureError(
                    f"Aborted capture contains {len(sample_rows)} observation sample(s) (minimum 2)"
                )
            raise PermanentCaptureError(
                "JSONL file contains neither valid capture metadata nor observation samples"
            )

    elif suffix == ".json":
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            if partial_retry_budget_left:
                raise TransientReadinessError(f"Incomplete JSON write: {exc}") from exc
            raise PermanentCaptureError(f"Malformed JSON payload: {exc}") from exc

        samples: list[dict[str, Any]] = []
        if isinstance(payload, list):
            if not payload:
                raise PermanentCaptureError("JSON sample array is empty")
            for item in payload:
                if not isinstance(item, dict):
                    raise PermanentCaptureError("Malformed JSON array item: expected object")
                samples.append(item)
            first = samples[0]
            if any(k in first for k in ("ReplayId", "ReplayID", "TrackId", "TrackID")) and not any(
                _has_vector_hint(r) for r in samples
            ):
                raise PermanentCaptureError(
                    "JSON contains replay summary metadata without telemetry samples"
                )
            for key in ("run_id", "runId", "player_id", "playerId", "is_spectated_ghost"):
                if key in first:
                    meta[key] = first[key]
        elif isinstance(payload, dict):
            meta = {
                k: v for k, v in payload.items() if k not in ("samples", "frames", "telemetry")
            }
            raw_list = payload.get("samples") or payload.get("frames") or payload.get("telemetry")
            if not isinstance(raw_list, list):
                raise PermanentCaptureError(
                    "JSON telemetry object missing 'samples', 'frames', or 'telemetry' list"
                )
            for item in raw_list:
                if not isinstance(item, dict):
                    raise PermanentCaptureError("Malformed telemetry sample entry in JSON")
                samples.append(item)
        else:
            raise PermanentCaptureError("Unsupported JSON root type for telemetry")

        if len(samples) < 2:
            if len(samples) == 1 and _has_vector_hint(samples[0]):
                raise IgnoredCaptureError(
                    "Aborted JSON capture contains 1 observation sample (minimum 2)"
                )
            raise PermanentCaptureError(
                f"JSON telemetry must contain at least 2 valid samples (got {len(samples)})"
            )

    elif suffix == ".csv":
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise PermanentCaptureError("CSV file missing header row")
        col_set = set(reader.fieldnames)
        header_probe = {c: 0.0 for c in col_set}
        if not _has_vector_hint(header_probe):
            raise PermanentCaptureError("CSV header missing position columns")
        rows = list(reader)
        if len(rows) < 2:
            raise IgnoredCaptureError(
                f"Aborted CSV capture contains {len(rows)} row(s) (minimum 2)"
            )
        first = rows[0]
        for key in ("run_id", "runId", "player_id", "playerId", "is_spectated_ghost"):
            if key in first and first[key]:
                meta[key] = first[key]
    else:
        raise PermanentCaptureError(f"Unsupported file extension '{suffix}'")

    digest = hashlib.sha256(raw).hexdigest()
    candidate_run_id, player_id, is_reference = _resolve_role_and_ids(
        meta, role=role, fallback_stem=path.stem
    )
    return TelemetryProbeResult(
        content_sha256=digest,
        file_size=size,
        mtime_ns=mtime_ns,
        candidate_run_id=candidate_run_id,
        player_id=player_id,
        is_reference=is_reference,
    )
