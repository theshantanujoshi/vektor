"""Records and typed errors for the practice lifecycle."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from vektor.practice.tombstones import TombstoneReadinessError

SessionSource = Literal["manual", "auto_grouped", "split", "backfill"]
SessionStatus = Literal["open", "closed"]
AssignmentSource = Literal["manual", "auto", "split", "backfill", "cancel_restore"]
CurationStatus = Literal["active", "excluded", "deleting"]


class SessionNotFoundError(KeyError):
    """The requested practice session does not exist."""


class SessionConflictError(ValueError):
    """A practice session operation conflicts with existing state."""


class PracticeSessionRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    session_id: str
    player_id: str
    comparability_key: str
    title: str
    status: SessionStatus
    source: SessionSource
    started_at: str
    ended_at: str | None
    notes: str | None
    created_at: str
    updated_at: str


class SessionRunRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: str
    session_id: str
    comparability_key: str
    assigned_by: AssignmentSource
    assigned_at: str


class CurationRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: str
    curation_status: CurationStatus
    reason: str | None
    notes: str | None
    created_at: str
    updated_at: str


class ProgressionRun(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: str
    session_id: str | None
    created_at: datetime
    total_time_ms: float
    best_so_far_ms: float


class ProgressionReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    player_id: str
    comparability_key: str
    sessions: tuple[PracticeSessionRecord, ...]
    runs: tuple[ProgressionRun, ...]
    best_time_ms: float | None


class PracticeSchemaCorruptError(TombstoneReadinessError):
    """The practice database is incomplete, inconsistent, or non-regular."""


class PracticeSchemaVersionError(TombstoneReadinessError):
    """The database was written with a newer practice schema."""
