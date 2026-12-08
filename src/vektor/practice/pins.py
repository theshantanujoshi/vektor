"""Capture overlay pin identity and apply verified deletion intents."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import tempfile
from collections.abc import Mapping
from contextlib import closing, nullcontext
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, ValidationError

from vektor.overlay.prefs import MapOverlayPin, OverlayPrefs, OverlayPrefsStore
from vektor.practice.tombstones import TombstoneReadinessError, lifecycle_operation_lock

PinIdentityMode = Literal["generation_token", "observational_timestamp_only", "unverified"]
PinCaptureStatus = Literal["captured_present", "captured_absent", "unverified"]
PinFileInspectionState = Literal[
    "not_inspected",
    "absent_file",
    "present_no_pin",
    "present_with_pin",
    "empty_or_malformed",
    "io_error",
]


class Stage0PinIdentity(BaseModel):
    model_config = ConfigDict(frozen=True)

    identity_mode: PinIdentityMode
    generation_id: str | None = None
    capture_status: PinCaptureStatus
    prefs_path: str | None = None
    map_uid: str
    pin_present: bool = False
    comparability_key: str | None = None
    hypothesis_id: str | None = None
    updated_at: str | None = None
    pin_sha256: str | None = None
    capture_detail: str | None = None


class PinClearExecutionResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["applied", "superseded", "deferred_unverified", "pending"]
    resolution_code: str
    file_state: PinFileInspectionState = "not_inspected"
    detail: str | None = None
    observed_pin_json: str | None = None


class PinSnapshotReader(Protocol):
    def capture_pin_identity(self, map_uid: str) -> Stage0PinIdentity: ...


class PinClearExecutor(Protocol):
    def execute(self, row: Mapping[str, Any]) -> PinClearExecutionResult: ...


class PinGenerationProvider(Protocol):
    @property
    def is_durable_nonreusable(self) -> bool: ...

    def current_generation_id(self, map_uid: str, *, pin: MapOverlayPin | None) -> str | None: ...


@runtime_checkable
class _PinGenerationWriter(Protocol):
    def _replace_prefs_locked(
        self, map_uid: str, *, prefs_path: Path, before: bytes | None, after: bytes
    ) -> None: ...


class PinClearConfigurationError(TombstoneReadinessError):
    """The pin executor's configured identity or lock guarantees are insufficient."""


class _PrefsDriftError(OSError):
    """Preferences changed after inspection and before replacement."""


def _is_reparse_point(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _require_directory(path: Path) -> None:
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or _is_reparse_point(info):
        raise NotADirectoryError(f"Expected a regular directory at {path}")


def _regular_file_exists(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        _require_directory(path.parent)
        return False
    if not stat.S_ISREG(info.st_mode) or _is_reparse_point(info):
        raise OSError(f"Expected a regular file at {path}")
    return True


def _read_regular_file(path: Path) -> bytes | None:
    if not _regular_file_exists(path):
        return None
    with path.open("rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise OSError(f"Expected a regular file at {path}")
        return stream.read()


def _file_digest(raw: bytes | None) -> str | None:
    return hashlib.sha256(raw).hexdigest() if raw is not None else None


def _parse_prefs(raw: bytes | None) -> OverlayPrefs:
    return (
        OverlayPrefs.model_validate_json(raw.decode("utf-8")) if raw is not None else OverlayPrefs()
    )


def _encode_prefs(prefs: OverlayPrefs) -> bytes:
    return prefs.model_dump_json(indent=2).encode("utf-8")


def _fsync_directory(path: Path) -> None:
    if os.name != "nt":
        directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def _replace_prefs_file(path: Path, *, before: bytes | None, after: bytes) -> None:
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".overlay_prefs_", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(after)
            stream.flush()
            os.fsync(stream.fileno())
        if _file_digest(_read_regular_file(path)) != _file_digest(before):
            raise _PrefsDriftError(f"Overlay preferences changed during replacement at {path}")
        os.replace(name, path)
        _fsync_directory(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def _nonblank(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _valid_timestamp(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _valid_pin(pin: MapOverlayPin) -> bool:
    return (
        _nonblank(pin.comparability_key)
        and "updated_at" in pin.model_fields_set
        and _valid_timestamp(pin.updated_at)
    )


def _pin_digest(pin: MapOverlayPin) -> str:
    encoded = json.dumps(
        pin.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _generation_id(
    provider: PinGenerationProvider | None, map_uid: str, pin: MapOverlayPin | None
) -> str | None:
    try:
        if provider is not None and provider.is_durable_nonreusable:
            value = provider.current_generation_id(map_uid, pin=pin)
            return value if _nonblank(value) else None
    except Exception:
        return None
    return None


def _nominal_path(path: Path) -> Path:
    # Resolve the parent and inspect the final directory entry with lstat.
    return path.parent.resolve(strict=False) / path.name


class LocalOverlayPinSnapshotReader:
    """Read overlay preferences and optionally verify durable pin continuity."""

    def __init__(
        self,
        base_dir: Path | str,
        *,
        prefs_store: OverlayPrefsStore | None = None,
        pin_generation_provider: PinGenerationProvider | None = None,
    ) -> None:
        self.base_dir = Path(base_dir).expanduser().absolute()
        self.prefs_store = prefs_store
        self.prefs_path = (
            prefs_store.prefs_path if prefs_store else self.base_dir / "overlay_prefs.json"
        )
        self.pin_generation_provider = pin_generation_provider

    def capture_pin_identity(self, map_uid: str) -> Stage0PinIdentity:
        path = str(self.prefs_path.absolute())
        try:
            path = str(_nominal_path(self.prefs_path))
            lifecycle = nullcontext()
            if self.pin_generation_provider is not None:
                _require_directory(self.base_dir)
                lifecycle = lifecycle_operation_lock(self.base_dir)
            prefs_lock = self.prefs_store._lock if self.prefs_store is not None else nullcontext()
            with lifecycle, prefs_lock:
                pin = _parse_prefs(_read_regular_file(self.prefs_path)).pinned_by_map.get(map_uid)
                return self._capture_pin(map_uid, path, pin)
        except (OSError, RuntimeError, UnicodeError, ValidationError) as exc:
            return Stage0PinIdentity(
                identity_mode="unverified",
                capture_status="unverified",
                prefs_path=path,
                map_uid=map_uid,
                capture_detail=f"Stage 0 could not read overlay preferences: {exc}",
            )

    def _capture_pin(self, map_uid: str, path: str, pin: MapOverlayPin | None) -> Stage0PinIdentity:
        mode: PinIdentityMode = "observational_timestamp_only"
        capture: PinCaptureStatus = "captured_present" if pin is not None else "captured_absent"
        generation = None
        if pin is not None and not _valid_pin(pin):
            detail = "Missing or invalid pin timestamp or comparability key"
        elif self.pin_generation_provider is not None:
            generation = _generation_id(self.pin_generation_provider, map_uid, pin)
            mode = "generation_token"
            detail = (
                None if generation is not None else "Unable to verify pin generation continuity"
            )
        else:
            detail = None
        return Stage0PinIdentity(
            identity_mode="unverified" if detail is not None else mode,
            capture_status="unverified" if detail is not None else capture,
            generation_id=generation,
            prefs_path=path,
            map_uid=map_uid,
            pin_present=pin is not None,
            comparability_key=pin.comparability_key if pin is not None else None,
            hypothesis_id=pin.hypothesis_id if pin is not None else None,
            updated_at=pin.updated_at if pin is not None else None,
            pin_sha256=_pin_digest(pin) if pin is not None else None,
            capture_detail=detail,
        )


def _stage0_targets(row: Mapping[str, Any]) -> set[str] | None:
    capture = row.get("stage0_pin_capture_status")
    mode = row.get("stage0_pin_identity_mode")
    if capture not in ("captured_present", "captured_absent") or mode not in (
        "generation_token",
        "observational_timestamp_only",
    ):
        return None
    if mode == "generation_token" and not _nonblank(row.get("stage0_pin_generation_id")):
        return None
    if capture == "captured_present" and not (
        _nonblank(row.get("stage0_pin_comparability_key"))
        and _nonblank(row.get("stage0_pin_sha256"))
        and _valid_timestamp(row.get("stage0_pin_updated_at"))
        and isinstance(row.get("stage0_pin_hypothesis_id"), (str, type(None)))
    ):
        return None
    if (
        not _nonblank(row.get("map_uid"))
        or not _nonblank(row.get("comparability_key"))
        or row.get("clear_if_empty_comp") not in (0, 1)
    ):
        return None
    try:
        values = json.loads(row.get("target_hypothesis_ids_json"))
    except (TypeError, ValueError):
        return None
    if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
        return None
    return set(values)


class SynchronizedOverlayPinClearExecutor:
    """Resolve a verified pin-clear intent while holding both lifecycle and preferences locks.

    Timestamp-only identity is available for tests and cannot establish production continuity.
    """

    def __init__(
        self,
        base_dir: Path | str,
        *,
        prefs_store: OverlayPrefsStore | None = None,
        pin_generation_provider: PinGenerationProvider | None = None,
        run_db_path: Path | str | None = None,
        require_generation_identity: bool = True,
        all_pin_writers_lifecycle_locked: bool = False,
        allow_observational_timestamp_test_only: bool = False,
    ) -> None:
        if require_generation_identity:
            if (
                pin_generation_provider is None
                or not pin_generation_provider.is_durable_nonreusable
                or not all_pin_writers_lifecycle_locked
            ):
                raise PinClearConfigurationError(
                    "Production pin clearing requires a durable generation provider and lifecycle "
                    "lock participation by every pin writer"
                )
        elif not allow_observational_timestamp_test_only:
            raise PinClearConfigurationError(
                "Timestamp-only pin clearing requires explicit test mode"
            )
        self.base_dir = Path(base_dir).expanduser().resolve()
        self.run_db_path = (
            Path(run_db_path).absolute() if run_db_path else self.base_dir / "vektor.db"
        )
        self.prefs_store = (
            prefs_store if prefs_store is not None else OverlayPrefsStore(self.base_dir)
        )
        self.pin_generation_provider = pin_generation_provider
        self.require_generation_identity = require_generation_identity
        self.snapshot_reader = LocalOverlayPinSnapshotReader(
            self.base_dir,
            prefs_store=self.prefs_store,
            pin_generation_provider=pin_generation_provider,
        )

    def execute(self, row: Mapping[str, Any]) -> PinClearExecutionResult:
        with lifecycle_operation_lock(self.base_dir), self.prefs_store._lock:
            return self._execute_locked(row)

    def recover_generations(self) -> None:
        recover = getattr(self.pin_generation_provider, "recover", None)
        if recover is not None:
            recover()

    def _execute_locked(self, row: Mapping[str, Any]) -> PinClearExecutionResult:
        path = self.prefs_store.prefs_path
        if not self._paths_match(row.get("stage0_prefs_path"), path):
            return _deferred("prefs_path_mismatch")
        capture = row.get("stage0_pin_capture_status")
        mode = row.get("stage0_pin_identity_mode")
        if capture == "unverified" or mode == "unverified":
            return _deferred("unverified_stage0_identity")
        targets = _stage0_targets(row)
        if targets is None:
            return _deferred("invalid_stage0_pin_metadata")
        if self.require_generation_identity and mode != "generation_token":
            return _deferred("legacy_timestamp_only_intent_unverified")
        try:
            before = _read_regular_file(path)
            prefs = _parse_prefs(before)
        except OSError as exc:
            return _pending("prefs_io_error", "io_error", exc)
        except (UnicodeError, ValidationError) as exc:
            return _pending("empty_or_malformed_prefs_file", "empty_or_malformed", exc)

        map_uid = row["map_uid"]
        pin = prefs.pinned_by_map.get(map_uid)
        if pin is None:
            state = "absent_file" if before is None else "present_no_pin"
            if mode == "generation_token" and not _generation_id(
                self.pin_generation_provider, map_uid, None
            ):
                return _deferred("unreliable_live_pin_identity", state)
            return PinClearExecutionResult(
                status="applied",
                file_state=state,
                resolution_code="observed_absent_file" if before is None else "observed_absent_pin",
            )
        if capture == "captured_absent":
            return _superseded("pin_created_after_stage0", pin)
        if not _valid_pin(pin):
            return _deferred("unreliable_live_pin_identity", "present_with_pin", pin)
        if mode == "generation_token":
            live_generation = _generation_id(self.pin_generation_provider, map_uid, pin)
            if live_generation is None:
                return _deferred("unreliable_live_pin_identity", "present_with_pin", pin)
            if live_generation != row["stage0_pin_generation_id"]:
                return _superseded("pin_changed_since_stage0", pin)
        if not self._pin_matches(row, pin):
            return _superseded("pin_changed_since_stage0", pin)

        pred1_deleted_hyp = pin.hypothesis_id is not None and pin.hypothesis_id in targets
        pred2_empty_comp = False
        live_active_count = 0
        if not pred1_deleted_hyp and row["clear_if_empty_comp"]:
            try:
                live_active_count = self._comparability_run_count(row["comparability_key"])
            except (OSError, sqlite3.Error) as exc:
                return _pending("core_db_unavailable", "present_with_pin", exc)
            pred2_empty_comp = (
                live_active_count == 0 and pin.comparability_key == row["comparability_key"]
            )
        if not (pred1_deleted_hyp or pred2_empty_comp):
            return _superseded(
                "comparability_repopulated" if live_active_count > 0 else "predicate_not_matched",
                pin,
            )

        pins = dict(prefs.pinned_by_map)
        del pins[map_uid]
        after = _encode_prefs(prefs.model_copy(update={"pinned_by_map": pins}))
        try:
            provider = self.pin_generation_provider
            if isinstance(provider, _PinGenerationWriter):
                provider._replace_prefs_locked(map_uid, prefs_path=path, before=before, after=after)
            else:
                _replace_prefs_file(path, before=before, after=after)
        except _PrefsDriftError as exc:
            return _pending("external_prefs_drift", "present_with_pin", exc)
        except (OSError, sqlite3.Error) as exc:
            return _pending("prefs_io_error", "present_with_pin", exc)
        return PinClearExecutionResult(
            status="applied",
            resolution_code="cleared_by_executor",
            file_state="present_with_pin",
            observed_pin_json=pin.model_dump_json(),
        )

    @staticmethod
    def _paths_match(captured: object, path: Path) -> bool:
        if not isinstance(captured, str) or not captured:
            return False
        try:
            expected = Path(captured)
            nominal = _nominal_path(path)
            return expected == nominal or expected.resolve(strict=False) == nominal
        except (OSError, RuntimeError, ValueError):
            return False

    @staticmethod
    def _pin_matches(row: Mapping[str, Any], pin: MapOverlayPin) -> bool:
        return (
            pin.comparability_key == row["stage0_pin_comparability_key"]
            and pin.hypothesis_id == row.get("stage0_pin_hypothesis_id")
            and pin.updated_at == row["stage0_pin_updated_at"]
            and _pin_digest(pin) == row["stage0_pin_sha256"]
        )

    def _comparability_run_count(self, comparability_key: str) -> int:
        if not _regular_file_exists(self.run_db_path):
            raise FileNotFoundError(f"Core database is missing at {self.run_db_path}")
        with closing(_connect_read_only(self.run_db_path)) as conn:
            run_ids = {
                run_id
                for (run_id,) in conn.execute(
                    "SELECT run_id FROM runs WHERE comparability_key = ?", (comparability_key,)
                )
            }
        practice_db = self.base_dir / "practice.db"
        if run_ids and _regular_file_exists(practice_db):
            with closing(_connect_read_only(practice_db)) as conn:
                run_ids.difference_update(
                    run_id
                    for (run_id,) in conn.execute(
                        "SELECT run_id FROM pending_deletes WHERE stage <> 'finalized'"
                    )
                )
        return len(run_ids)


def _connect_read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=15.0)


def _pending(code: str, state: PinFileInspectionState, error: Exception) -> PinClearExecutionResult:
    return PinClearExecutionResult(
        status="pending", resolution_code=code, file_state=state, detail=str(error)
    )


def _deferred(
    code: str, state: PinFileInspectionState = "not_inspected", pin: MapOverlayPin | None = None
) -> PinClearExecutionResult:
    return PinClearExecutionResult(
        status="deferred_unverified",
        resolution_code=code,
        file_state=state,
        detail=code,
        observed_pin_json=pin.model_dump_json() if pin is not None else None,
    )


def _superseded(code: str, pin: MapOverlayPin) -> PinClearExecutionResult:
    return PinClearExecutionResult(
        status="superseded",
        resolution_code=code,
        file_state="present_with_pin",
        detail=code,
        observed_pin_json=pin.model_dump_json(),
    )
