"""Durable pin generations for all lifecycle-coordinated overlay preferences writers."""

from __future__ import annotations

import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt, model_validator

from vektor.overlay.prefs import MapOverlayPin, OverlayPrefs, OverlayPrefsStore
from vektor.practice.pins import (
    _encode_prefs,
    _file_digest,
    _fsync_directory,
    _nominal_path,
    _parse_prefs,
    _PrefsDriftError,
    _read_regular_file,
    _regular_file_exists,
    _replace_prefs_file,
)
from vektor.practice.tombstones import is_lifecycle_operation_lock_held, lifecycle_operation_lock

_Digest = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]


class _InFlight(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    map_uid: str
    pending_generation: PositiveInt
    expected_pre_file_sha256: _Digest | None
    expected_post_file_sha256: _Digest


class _GenerationState(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    version: Literal[1]
    epoch: UUID
    sequence: NonNegativeInt
    file_sha256: _Digest | None
    generations: dict[str, PositiveInt]
    in_flight: _InFlight | None

    @classmethod
    def initialize(cls, digest: str | None) -> _GenerationState:
        return cls(
            version=1,
            epoch=uuid4(),
            sequence=0,
            file_sha256=digest,
            generations={},
            in_flight=None,
        )

    @model_validator(mode="after")
    def _check_sequence(self) -> _GenerationState:
        allocated = set(self.generations.values())
        if len(allocated) != len(self.generations) or max(allocated, default=0) > self.sequence:
            raise ValueError("Inconsistent pin generation sequence")
        transition = self.in_flight
        if transition is not None and (
            transition.pending_generation != self.sequence
            or transition.pending_generation in allocated
            or transition.expected_pre_file_sha256 != self.file_sha256
        ):
            raise ValueError("Inconsistent in-flight pin generation")
        return self


class DurablePinGenerationStore:
    """Journal per-map generations against the exact bytes of the preferences document.

    All cooperating writes use the lifecycle lock, then the preferences lock. The SQLite
    journal commits the reservation before the preferences replacement and commits the new
    generation only after verification. An unresolved reservation is unreadable until recovery.
    """

    is_durable_nonreusable = True

    def __init__(
        self, base_dir: Path | str, *, prefs_store: OverlayPrefsStore | None = None
    ) -> None:
        self.base_dir = Path(base_dir).expanduser().resolve()
        self.prefs_store = (
            prefs_store if prefs_store is not None else OverlayPrefsStore(self.base_dir)
        )
        if self.prefs_store.base_dir.resolve() != self.base_dir:
            raise ValueError("The preferences store must share the pin lifecycle directory")
        self.db_path = self.base_dir / "pin_generations.db"

    def current_generation_id(self, map_uid: str, *, pin: MapOverlayPin | None) -> str | None:
        with lifecycle_operation_lock(self.base_dir):
            # The lifecycle lock already excludes cooperating writers. The caller may also
            # hold the non-reentrant preferences lock while comparing its own read.
            raw = _read_regular_file(self.prefs_store.prefs_path)
            if _parse_prefs(raw).pinned_by_map.get(map_uid) != pin:
                return None
            digest = _file_digest(raw)
            state = self._load_state()
            if state is None:
                state = _GenerationState.initialize(digest)
            if state.in_flight is not None or digest != state.file_sha256:
                return None
            generation = state.generations.get(map_uid)
            if generation is None:
                state = self._advance_map(state, map_uid)
                self._save_state(state)
                generation = state.sequence
            return f"{state.epoch}:{generation}"

    def pin_map(
        self, map_uid: str, *, comparability_key: str, hypothesis_id: str | None = None
    ) -> OverlayPrefs:
        """Install a pin and reserve a new generation even when its bytes match."""
        return self._write_pin(
            map_uid, MapOverlayPin(comparability_key=comparability_key, hypothesis_id=hypothesis_id)
        )

    def clear_pin(self, map_uid: str) -> OverlayPrefs:
        """Clear an operator's pin while advancing the same generation journal."""
        return self._write_pin(map_uid, None)

    def recover(self) -> None:
        """Bind an unresolved transition to a newly allocated generation after inspection."""
        with lifecycle_operation_lock(self.base_dir), self.prefs_store._lock:
            raw = _read_regular_file(self.prefs_store.prefs_path)
            _parse_prefs(raw)
            self._recover_locked(raw)

    def _write_pin(self, map_uid: str, pin: MapOverlayPin | None) -> OverlayPrefs:
        with lifecycle_operation_lock(self.base_dir), self.prefs_store._lock:
            path = self.prefs_store.prefs_path
            before = _read_regular_file(path)
            prefs = _parse_prefs(before)
            self._recover_locked(before)
            if pin is None and before is None:
                return prefs
            pins = dict(prefs.pinned_by_map)
            if pin is None:
                pins.pop(map_uid, None)
            else:
                pins[map_uid] = pin
            updated = prefs.model_copy(update={"pinned_by_map": pins})
            self._replace_prefs_locked(
                map_uid, prefs_path=path, before=before, after=_encode_prefs(updated)
            )
            return updated

    def _replace_prefs_locked(
        self, map_uid: str, *, prefs_path: Path, before: bytes | None, after: bytes
    ) -> None:
        if not is_lifecycle_operation_lock_held(self.base_dir):
            raise RuntimeError("Updating pin generations requires the lifecycle lock")
        if _nominal_path(prefs_path) != _nominal_path(self.prefs_store.prefs_path):
            raise _PrefsDriftError("The generation journal is bound to another preferences path")
        state = self._load_state()
        before_digest = _file_digest(before)
        after_digest = _file_digest(after)
        assert after_digest is not None
        if state is None or state.in_flight is not None or state.file_sha256 != before_digest:
            raise _PrefsDriftError("The generation journal changed before preferences replacement")

        reservation = _InFlight(
            map_uid=map_uid,
            pending_generation=state.sequence + 1,
            expected_pre_file_sha256=before_digest,
            expected_post_file_sha256=after_digest,
        )
        self._save_state(
            state.model_copy(
                update={
                    "sequence": reservation.pending_generation,
                    "in_flight": reservation,
                }
            )
        )
        _replace_prefs_file(prefs_path, before=before, after=after)
        if _file_digest(_read_regular_file(prefs_path)) != after_digest:
            raise _PrefsDriftError("Overlay preferences changed after replacement")
        self._save_state(
            state.model_copy(
                update={
                    "sequence": reservation.pending_generation,
                    "file_sha256": after_digest,
                    "generations": {**state.generations, map_uid: reservation.pending_generation},
                }
            )
        )

    def _recover_locked(self, raw: bytes | None) -> None:
        digest = _file_digest(raw)
        state = self._load_state()
        if state is None:
            self._save_state(_GenerationState.initialize(digest))
            return
        transition = state.in_flight
        if transition is None and state.file_sha256 == digest:
            return

        recognized = digest == state.file_sha256 or (
            transition is not None and digest == transition.expected_post_file_sha256
        )
        state = state.model_copy(
            update={
                "file_sha256": digest,
                "generations": state.generations if recognized else {},
                "in_flight": None,
            }
        )
        if transition is not None:
            # A byte-identical replacement leaves the same digest on either side of a crash.
            # Every interrupted reservation retires both generations for the affected map.
            state = self._advance_map(state, transition.map_uid)
        self._save_state(state)

    @staticmethod
    def _advance_map(state: _GenerationState, map_uid: str) -> _GenerationState:
        next_generation = state.sequence + 1
        return state.model_copy(
            update={
                "sequence": next_generation,
                "generations": {**state.generations, map_uid: next_generation},
            }
        )

    def _load_state(self) -> _GenerationState | None:
        if not _regular_file_exists(self.db_path):
            return None
        with closing(self._connect(self.db_path)) as conn:
            row = conn.execute("SELECT payload FROM generation_state WHERE id = 1").fetchone()
        if row is None:
            raise sqlite3.DatabaseError("Missing durable pin generation state")
        return _GenerationState.model_validate_json(row[0])

    def _save_state(self, state: _GenerationState) -> None:
        if not _regular_file_exists(self.db_path):
            self._initialize_state(state)
            return
        with closing(self._connect(self.db_path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                "UPDATE generation_state SET payload = ? WHERE id = 1", (state.model_dump_json(),)
            )
            if cursor.rowcount != 1:
                raise sqlite3.DatabaseError("Missing durable pin generation state")

    def _initialize_state(self, state: _GenerationState) -> None:
        fd, name = tempfile.mkstemp(dir=self.base_dir, prefix=".pin_generations_")
        os.close(fd)
        staging = Path(name)
        try:
            with closing(self._connect(staging)) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("""
                    CREATE TABLE generation_state (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        payload TEXT NOT NULL
                    )
                """)
                conn.execute(
                    "INSERT INTO generation_state VALUES (1, ?)", (state.model_dump_json(),)
                )
            os.replace(staging, self.db_path)
            _fsync_directory(self.base_dir)
        finally:
            staging.unlink(missing_ok=True)

    @staticmethod
    def _connect(path: Path) -> sqlite3.Connection:
        # Read-write mode lets SQLite recover its rollback journal after a process crash.
        conn = sqlite3.connect(
            f"{path.as_uri()}?mode=rw", uri=True, timeout=15.0, isolation_level=None
        )
        try:
            conn.execute("PRAGMA synchronous = EXTRA")
        except BaseException:
            conn.close()
            raise
        return conn
